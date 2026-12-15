from calendar import monthrange
from datetime import datetime, timedelta
from uuid import UUID, uuid5

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

from accounts.models import User
from common.monetization import (
    CREDIT_UNITS_PER_CREDIT,
    SUBSCRIPTION_BONUS_CREDITS,
    SUBSCRIPTION_BONUS_PACKS,
)

from .actions import BillingError, lock_accounts, record_entry, sync_supporter
from .models import (
    ComplimentarySupporter,
    Provider,
    StarBalance,
    StarEntry,
    Subscription,
    SubscriptionPeriod,
    TicketGrant,
)


def _reason(reason: str, actor: User | None) -> str:
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 255:
        raise BillingError("A reason of up to 255 characters is required.")
    if actor and (not actor.is_active or not actor.is_staff):
        raise BillingError("Only active staff can grant account benefits.")
    return reason.strip()


@transaction.atomic
def grant_tickets(
    user: User, tickets: int, reason: str, reference: UUID, *, actor: User | None = None
) -> TicketGrant:
    reason = _reason(reason, actor)
    if isinstance(tickets, bool) or not isinstance(tickets, int) or not 1 <= tickets <= 1_000_000:
        raise BillingError("Grant between 1 and 1,000,000 whole tickets.")
    if not isinstance(reference, UUID):
        raise BillingError("A grant reference is required.")
    locked = lock_accounts([user.pk])[user.pk]
    if not locked.is_active:
        raise BillingError("This account is closed.")
    grant, created = TicketGrant.objects.get_or_create(
        pk=reference,
        defaults={"user": locked, "tickets": tickets, "reason": reason, "granted_by": actor},
    )
    if grant.user_id != locked.pk or grant.tickets != tickets or grant.reason != reason:
        raise BillingError("That reference belongs to a different ticket grant.")
    if created:
        balance, _ = StarBalance.objects.get_or_create(user=locked)
        grant.entry = record_entry(balance, StarEntry.Kind.GIFT, tickets * CREDIT_UNITS_PER_CREDIT)
        grant.save(update_fields=["entry"])
    return grant


@transaction.atomic
def grant_supporter(
    user: User,
    reason: str,
    reference: UUID,
    *,
    expires_at: datetime | None = None,
    actor: User | None = None,
) -> ComplimentarySupporter:
    reason = _reason(reason, actor)
    if not isinstance(reference, UUID):
        raise BillingError("A grant reference is required.")
    locked = lock_accounts([user.pk])[user.pk]
    if not locked.is_active:
        raise BillingError("This account is closed.")
    existing = ComplimentarySupporter.objects.filter(pk=reference).first()
    if existing:
        if (
            existing.user_id != locked.pk
            or existing.reason != reason
            or existing.expires_at != expires_at
        ):
            raise BillingError("That reference belongs to a different Supporter grant.")
        return existing
    now = timezone.now()
    if expires_at and (timezone.is_naive(expires_at) or expires_at <= now):
        raise BillingError("Choose an expiry in the future, or leave it empty.")
    if (
        ComplimentarySupporter.objects.filter(user=locked, revoked_at__isnull=True)
        .filter(models.Q(expires_at__isnull=True) | models.Q(expires_at__gt=now))
        .exists()
    ):
        raise BillingError("This account already has complimentary Supporter access.")
    subscription, _ = Subscription.objects.get_or_create(
        provider=Subscription.COMPLIMENTARY,
        reference=str(reference),
        defaults={"user": locked, "auto_renews": False},
    )
    if subscription.user_id != locked.pk:
        raise BillingError("That reference belongs to another account.")
    grant = ComplimentarySupporter.objects.create(
        pk=reference,
        user=locked,
        subscription=subscription,
        reason=reason,
        expires_at=expires_at,
        granted_by=actor,
    )
    refresh_complimentary(grant)
    return grant


@transaction.atomic
def revoke_supporter(grant: ComplimentarySupporter) -> None:
    lock_accounts([grant.user_id])
    grant = ComplimentarySupporter.objects.get(pk=grant.pk)
    if grant.revoked_at is None:
        grant.revoked_at = timezone.now()
        grant.save(update_fields=["revoked_at"])
        # The current month ends now, taking its unused bonus packs with it.
        for period in SubscriptionPeriod.objects.filter(
            subscription_id=grant.subscription_id, ends_at__gt=grant.revoked_at
        ):
            period.ends_at = max(grant.revoked_at, period.starts_at + timedelta(microseconds=1))
            period.save(update_fields=["ends_at"])
        sync_supporter(grant.user_id)


def _add_month(moment: datetime, anchor: datetime | None = None) -> datetime:
    """A month after moment, on the anchor's day where the month has one, so a run that began
    on the 31st goes back to the 31st after February."""
    year, month = moment.year + (moment.month == 12), moment.month % 12 + 1
    day = min((anchor or moment).day, monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def _run_start(periods: list) -> datetime:
    start = periods[0].starts_at
    for before, after in zip(periods, periods[1:], strict=False):
        if after.starts_at != before.ends_at:
            start = after.starts_at
    return start


def _after_paid(user: User, moment: datetime) -> datetime:
    while True:
        paid = (
            SubscriptionPeriod.objects.filter(
                subscription__user=user,
                subscription__provider__in=Provider.values,
                starts_at__lte=moment,
                ends_at__gt=moment,
            )
            .order_by("-ends_at")
            .first()
        )
        if paid is None:
            return moment
        moment = paid.ends_at


def refresh_complimentary(grant: ComplimentarySupporter, now: datetime | None = None) -> int:
    """Start every complimentary month that's due, catching up missed ones. Months wait while
    a paid month runs, and pay nothing while payments are off or the account is suspended, so
    turning payments on doesn't hand out a backlog."""
    now = now or timezone.now()
    started = 0
    with transaction.atomic():
        user = lock_accounts([grant.user_id])[grant.user_id]
        grant = ComplimentarySupporter.objects.select_related("subscription").get(pk=grant.pk)
        if user.deleted_at or grant.revoked_at:
            return 0
        periods = list(grant.subscription.periods.order_by("starts_at"))
        cursor = periods[-1].ends_at if periods else grant.created_at
        anchor = _run_start(periods) if periods else cursor
        if grant.catch_up_from and grant.catch_up_from > cursor:
            cursor = anchor = grant.catch_up_from
        while True:
            resumed = _after_paid(user, cursor)
            if resumed != cursor:
                cursor = anchor = resumed
            if cursor > now or (grant.expires_at and cursor >= grant.expires_at):
                break
            ends_at = _add_month(cursor, anchor)
            if grant.expires_at:
                ends_at = min(ends_at, grant.expires_at)
            paying = settings.MONETIZATION_ENABLED and user.is_active
            SubscriptionPeriod.objects.create(
                subscription=grant.subscription,
                starts_at=cursor,
                ends_at=ends_at,
                bonus_packs_remaining=SUBSCRIPTION_BONUS_PACKS if paying else 0,
            )
            if paying:
                grant_tickets(
                    user,
                    SUBSCRIPTION_BONUS_CREDITS,
                    "Complimentary Supporter monthly tickets",
                    uuid5(grant.pk, cursor.isoformat()),
                )
            cursor = ends_at
            started += 1
        sync_supporter(user.pk)
    return started


def refresh_all_complimentary() -> tuple[int, int]:
    """Returns how many months were started and how many grants failed."""
    started = failed = 0
    now = timezone.now()
    for grant in (
        ComplimentarySupporter.objects.filter(
            revoked_at__isnull=True, user__deleted_at__isnull=True
        )
        .filter(models.Q(expires_at__isnull=True) | models.Q(expires_at__gt=now))
        .order_by("created_at")
    ):
        try:
            started += refresh_complimentary(grant, now)
        except Exception:  # noqa: BLE001 - one bad grant shouldn't hold up everyone else's months
            failed += 1
    return started, failed
