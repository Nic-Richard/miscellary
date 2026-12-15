from collections import Counter

from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone

from accounts.emails import send_set_removed_email
from accounts.models import User
from billing.actions import lock_accounts, record_entry
from billing.models import StarBalance, StarEntry
from common.monetization import CREDIT_UNITS_PER_CREDIT, SUBSCRIPTION_BONUS_PACKS
from packs.models import OwnedCard, PackOpening, SetPoints
from social.models import Notification
from trades.models import TradeOffer

from .models import CardSet, SetRemoval

BATCH_SIZE = 100

# Shown to the creator when a set is removed from a Discord report, which has no free-text reason.
REPORT_REASONS = {
    "explicit": "It contains explicit or adult content.",
    "real_person": "It uses a real person in a way the Terms don't allow.",
    "stolen": "It uses photos or other content its creator doesn't have the rights to.",
    "harassment": "It harasses or abuses someone.",
    "spam": "It's spam.",
    "other": "It breaks the Terms of Service.",
}


class RemovalError(Exception):
    pass


def remove_set(
    card_set: CardSet, reason: str, *, removed_by=None, moderator: str = ""
) -> SetRemoval:
    """Platform removal for a serious Terms violation: the set and every distributed
    copy disappear, and pending trades touching those copies are cancelled. Refunds,
    reversed creator rewards and notices follow in finish_removal.

    A creator's own voluntary delete is CardSet.soft_delete(), which keeps copies.
    """
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason or len(reason) > 500:
        raise RemovalError("A reason of up to 500 characters is required.")
    with transaction.atomic():
        # Pack openings hold a share lock on the set row, so none can finish after this.
        card_set = CardSet.objects.select_for_update().get(pk=card_set.pk)
        existing = SetRemoval.objects.filter(card_set=card_set).first()
        if existing:
            return existing
        copies = OwnedCard.objects.filter(card__card_set=card_set)
        lost = {
            str(row["owner_id"]): row["total"]
            for row in copies.order_by().values("owner_id").annotate(total=Count("pk"))
        }
        offers = list(
            TradeOffer.objects.filter(
                status=TradeOffer.Status.PENDING, items__owned_card__in=copies
            )
            .distinct()
            .values_list("pk", "sender_id", "recipient_id")
        )
        cancelled: Counter[str] = Counter()
        for _, sender_id, recipient_id in offers:
            cancelled[str(sender_id)] += 1
            cancelled[str(recipient_id)] += 1
        TradeOffer.objects.filter(pk__in=[pk for pk, _, _ in offers]).update(
            status=TradeOffer.Status.CANCELLED, resolved_at=timezone.now()
        )
        copies.delete()
        SetPoints.objects.filter(card_set=card_set).delete()
        if card_set.status != CardSet.Status.REMOVED:
            card_set.soft_delete(removed_by_platform=True)
        return SetRemoval.objects.create(
            card_set=card_set,
            reason=reason,
            removed_by=removed_by,
            moderator=moderator,
            affected={"copies": lost, "trades": dict(cancelled), "bonus_packs": {}},
        )


def finish_removal(removal: SetRemoval) -> bool:
    """Refund ticket packs, take back creator rewards and return bonus packs, then notify
    everyone involved. Each batch commits on its own, so an interrupted run picks up where
    it stopped. Returns whether the removal was finished by this call."""
    while _refund_batch(removal):
        pass
    with transaction.atomic():
        removal = (
            SetRemoval.objects.select_for_update().select_related("card_set").get(pk=removal.pk)
        )
        if removal.processed_at:
            return False
        _notify(removal)
        removal.processed_at = timezone.now()
        removal.save(update_fields=["processed_at"])
    return True


def finish_pending_removals() -> tuple[int, int]:
    """Returns how many removals were finished and how many failed."""
    finished = failed = 0
    for removal in SetRemoval.objects.filter(processed_at__isnull=True).order_by("created_at"):
        try:
            finished += finish_removal(removal)
        except Exception:  # noqa: BLE001 - one stuck removal shouldn't hold up the others
            failed += 1
    return finished, failed


def _refund_batch(removal: SetRemoval) -> int:
    pending = PackOpening.objects.filter(
        card_set_id=removal.card_set_id,
        refunded_at__isnull=True,
        kind__in=[PackOpening.Kind.STARS, PackOpening.Kind.BONUS],
    )
    with transaction.atomic():
        removal = SetRemoval.objects.select_for_update().get(pk=removal.pk)
        batch = list(pending.order_by("pk").values_list("pk", flat=True)[:BATCH_SIZE])
        if not batch:
            return 0
        entries = list(
            StarEntry.objects.filter(
                opening_id__in=batch, kind__in=[StarEntry.Kind.SPEND, StarEntry.Kind.REWARD]
            )
        )
        accounts = lock_accounts(
            {*pending.filter(pk__in=batch).values_list("user_id", flat=True)}
            | {entry.user_id for entry in entries}
        )
        openings = list(
            pending.select_for_update(of=("self",))
            .filter(pk__in=batch)
            .select_related("subscription_period")
        )
        refundable = {opening.pk: opening for opening in openings}
        balances: dict = {}
        for entry in entries:
            # Closed accounts already gave up their balance, so there's nothing to settle.
            if entry.opening_id not in refundable or accounts[entry.user_id].deleted_at:
                continue
            balance = balances.get(entry.user_id)
            if balance is None:
                balance, _ = StarBalance.objects.get_or_create(user_id=entry.user_id)
                balances[entry.user_id] = balance
            kind = (
                StarEntry.Kind.SET_REFUND
                if entry.kind == StarEntry.Kind.SPEND
                else StarEntry.Kind.REVERSAL
            )
            record_entry(balance, kind, -entry.units, opening=refundable[entry.opening_id])
        now = timezone.now()
        restored = removal.affected.setdefault("bonus_packs", {})
        periods: dict = {}
        for opening in openings:
            period = periods.setdefault(opening.subscription_period_id, opening.subscription_period)
            if (
                opening.kind == PackOpening.Kind.BONUS
                and period
                and period.ends_at > now
                and period.bonus_packs_remaining < SUBSCRIPTION_BONUS_PACKS
                and not accounts[opening.user_id].deleted_at
            ):
                period.bonus_packs_remaining += 1
                period.save(update_fields=["bonus_packs_remaining"])
                restored[str(opening.user_id)] = restored.get(str(opening.user_id), 0) + 1
        removal.save(update_fields=["affected"])
        PackOpening.objects.filter(pk__in=refundable).update(refunded_at=now)
        return len(batch)


def _notify(removal: SetRemoval) -> None:
    card_set = removal.card_set
    details: dict[str, dict] = {}
    for key in ("copies", "trades", "bonus_packs"):
        for user_id, count in removal.affected.get(key, {}).items():
            details.setdefault(user_id, {})[key] = count
    settled = (
        StarEntry.objects.filter(
            opening__card_set=card_set,
            kind__in=[StarEntry.Kind.SET_REFUND, StarEntry.Kind.REVERSAL],
        )
        .order_by()
        .values("user_id", "kind")
        .annotate(units=Sum("units"))
    )
    for row in settled:
        key = "refunded_units" if row["kind"] == StarEntry.Kind.SET_REFUND else "reversed_units"
        details.setdefault(str(row["user_id"]), {})[key] = abs(row["units"])
    creator = details.setdefault(str(card_set.creator_id), {})
    creator.update({"creator": True, "reason": removal.reason})
    open_accounts = {
        str(pk)
        for pk in User.objects.filter(pk__in=details, deleted_at__isnull=True).values_list(
            "pk", flat=True
        )
    }
    Notification.objects.bulk_create(
        [
            Notification(
                recipient_id=user_id,
                kind=Notification.Kind.SET_REMOVED,
                card_set=card_set,
                detail=detail,
            )
            for user_id, detail in details.items()
            if user_id in open_accounts
        ]
    )


def send_notice_emails(limit: int = 50) -> tuple[int, int]:
    """Email removal notices one at a time, each marked sent in its own transaction.
    Returns how many notices were handled, including ones with nobody left to email, and how
    many failed and stay queued."""
    handled = 0
    failed: list = []
    for _ in range(limit):
        with transaction.atomic():
            notice = (
                Notification.objects.select_for_update(skip_locked=True, of=("self",))
                .filter(kind=Notification.Kind.SET_REMOVED, emailed_at__isnull=True)
                .exclude(pk__in=failed)
                .select_related("recipient", "card_set")
                .order_by("created_at")
                .first()
            )
            if notice is None:
                break
            user, card_set = notice.recipient, notice.card_set
            assert card_set is not None
            if user.deleted_at is None and user.email:
                owing = -min(
                    StarBalance.objects.filter(user=user).values_list("units", flat=True).first()
                    or 0,
                    0,
                )
                try:
                    send_set_removed_email(
                        user,
                        card_set.title,
                        notice_lines(notice.detail, owing if notice.detail.get("creator") else 0),
                        creator=bool(notice.detail.get("creator")),
                    )
                except Exception:  # noqa: BLE001 - one bad address shouldn't hold up the others
                    failed.append(notice.pk)
                    continue
            notice.emailed_at = timezone.now()
            notice.save(update_fields=["emailed_at"])
            handled += 1
    return handled, len(failed)


def tickets(units: int) -> str:
    return f"{units / CREDIT_UNITS_PER_CREDIT:,.3f}".rstrip("0").rstrip(".")


def notice_lines(detail: dict, owing_units: int = 0) -> list[str]:
    lines = []
    if detail.get("creator"):
        lines.append(f"The reason: {detail['reason']}")
    if detail.get("copies"):
        count = detail["copies"]
        lines.append(f"{count} {'copy' if count == 1 else 'copies'} from it left your collection.")
    if detail.get("refunded_units"):
        lines.append(
            f"You have {tickets(detail['refunded_units'])} tickets back for the packs you bought."
        )
    if detail.get("bonus_packs"):
        count = detail["bonus_packs"]
        lines.append(
            f"{count} monthly bonus {'pack was' if count == 1 else 'packs were'} returned to you."
        )
    if detail.get("trades"):
        count = detail["trades"]
        lines.append(
            f"{count} pending {'trade' if count == 1 else 'trades'} that included its cards "
            f"{'was' if count == 1 else 'were'} cancelled."
        )
    if detail.get("reversed_units"):
        lines.append(
            f"The {tickets(detail['reversed_units'])} tickets it earned you have been taken back."
        )
    if owing_units > 0:
        lines.append(
            f"That leaves you owing {tickets(owing_units)} tickets. You can't trade or spend "
            "tickets until it's paid off. Rewards from your other sets, membership tickets and "
            "ticket purchases pay it off first."
        )
    return lines
