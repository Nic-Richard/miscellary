import threading
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core import mail
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.lifecycle import delete_account
from billing import actions as billing
from billing.models import StarBalance, StarEntry
from billing.stats import creator_stats
from cards.models import CardSet, SetRemoval
from cards.publishing import publish_set
from cards.removal import (
    RemovalError,
    finish_pending_removals,
    finish_removal,
    remove_set,
    send_notice_emails,
)
from cards.tests.helpers import fill_publishable, make_set
from conftest import make_user
from packs import actions as packs
from packs.models import OwnedCard, PackOpening, SetPoints
from social.models import Notification
from trades import actions as trades
from trades.models import TradeOffer

pytestmark = pytest.mark.django_db
REASON = "It uses photos its creator doesn't have the rights to."


@pytest.fixture(autouse=True)
def enabled(settings):
    settings.MONETIZATION_ENABLED = True


def published(creator):
    card_set = make_set(creator)
    fill_publishable(card_set)
    assert publish_set(card_set) == []
    card_set.refresh_from_db()
    return card_set


def units(user) -> int:
    return StarBalance.objects.get(user=user).units


def notice(user) -> Notification:
    return Notification.objects.get(recipient=user, kind=Notification.Kind.SET_REMOVED)


def subscribe(user, reference="month-1"):
    now = timezone.now()
    start, end = now - timedelta(minutes=1), now + timedelta(days=30)
    return billing.grant_subscription_period(user, "web", reference, f"sub-{reference}", start, end)


def test_removal_refunds_buyers_and_takes_back_the_creator_reward(user):
    card_set = published(user)
    buyer, holder = make_user(), make_user()
    billing.grant_bundle(buyer, "web", "payment-1", "credits_125")
    SetPoints.objects.create(user=buyer, card_set=card_set, balance=20)
    opening = packs.open_pack_with_stars(buyer, card_set, uuid4(), 30000)
    packs.open_free_pack(holder, card_set)
    offer = trades.create_offer(
        buyer,
        holder,
        [opening.cards.first().pk],
        [OwnedCard.objects.filter(owner=holder).first().pk],
    )
    assert (units(buyer), units(user)) == (95000, 6000)

    removal = remove_set(card_set, f"  {REASON} ")

    card_set.refresh_from_db()
    assert card_set.status == CardSet.Status.REMOVED
    assert removal.reason == REASON
    assert not OwnedCard.objects.filter(card__card_set=card_set).exists()
    assert not SetPoints.objects.filter(card_set=card_set).exists()
    offer.refresh_from_db()
    assert offer.status == TradeOffer.Status.CANCELLED and offer.resolved_at
    assert units(buyer) == 95000

    assert finish_removal(removal)

    assert (units(buyer), units(user)) == (125000, 0)
    assert StarEntry.objects.filter(opening=opening, kind="set_refund").get().units == 30000
    assert StarEntry.objects.filter(opening=opening, kind="reversal").get().units == -6000
    size = packs.pack_size_for(card_set)
    assert notice(buyer).detail == {"copies": size, "trades": 1, "refunded_units": 30000}
    assert notice(holder).detail == {"copies": size, "trades": 1}
    assert notice(user).detail == {"creator": True, "reason": REASON, "reversed_units": 6000}
    assert notice(user).actor is None


def test_creator_who_spent_the_reward_is_left_owing_and_cannot_trade(user):
    card_set = published(user)
    other_set = published(make_user())
    buyer = make_user()
    billing.grant_bundle(buyer, "web", "payment-1", "credits_125")
    packs.open_pack_with_stars(buyer, card_set, uuid4(), 50000)
    SetPoints.objects.create(user=user, card_set=other_set, balance=40)
    packs.open_pack_with_stars(user, other_set, uuid4(), 10000)
    assert units(user) == 0

    finish_removal(remove_set(card_set, REASON))

    assert units(user) == -10000
    assert billing.trade_restricted(user)
    client = APIClient()
    client.force_authenticate(user)
    assert client.get(reverse("social:status")).json()["tickets"] == -10
    with pytest.raises(packs.PackError):
        packs.open_pack_with_stars(user, other_set, uuid4(), 50000)
    send_notice_emails()
    email = next(m for m in mail.outbox if m.to == [user.email])
    assert "We removed your set" in email.subject
    assert REASON in email.body
    assert "owing 10 tickets" in email.body


def test_own_purchases_and_rewards_skipped_while_inactive_settle_once(user):
    card_set = published(user)
    billing.grant_bundle(user, "web", "payment-1", "credits_125")
    packs.open_pack_with_stars(user, card_set, uuid4(), 50000)
    buyer = make_user()
    billing.grant_bundle(buyer, "web", "payment-2", "credits_125")
    user.is_active = False
    user.save(update_fields=["is_active"])
    packs.open_pack_with_stars(buyer, card_set, uuid4(), 50000)
    assert units(user) == 85000

    finish_removal(remove_set(card_set, REASON))

    assert units(user) == 125000
    assert units(buyer) == 125000
    assert StarEntry.objects.filter(kind="reversal").count() == 1
    assert Notification.objects.filter(recipient=user).count() == 1
    assert notice(user).detail["refunded_units"] == 50000
    assert notice(user).detail["reversed_units"] == 10000


def test_closed_accounts_are_skipped(user):
    card_set = published(user)
    buyer = make_user()
    billing.grant_bundle(buyer, "web", "payment-1", "credits_125")
    packs.open_pack_with_stars(buyer, card_set, uuid4(), 50000)
    delete_account(buyer)

    finish_removal(remove_set(card_set, REASON))

    assert units(buyer) == 0
    assert not StarEntry.objects.filter(user=buyer, kind="set_refund").exists()
    assert not Notification.objects.filter(recipient=buyer).exists()
    assert units(user) == 0


def test_bonus_packs_return_only_while_the_month_is_running(user):
    card_set = published(user)
    buyer = make_user()
    period = subscribe(buyer)
    packs.open_bonus_pack(buyer, card_set, uuid4())
    packs.open_bonus_pack(buyer, card_set, uuid4())
    late = make_user()
    late_period = subscribe(late, "month-2")
    packs.open_bonus_pack(late, card_set, uuid4())
    late_period.ends_at = timezone.now() - timedelta(seconds=1)
    late_period.save(update_fields=["ends_at"])

    finish_removal(remove_set(card_set, REASON))

    period.refresh_from_db()
    late_period.refresh_from_db()
    assert period.bonus_packs_remaining == 10
    assert late_period.bonus_packs_remaining == 9
    assert notice(buyer).detail["bonus_packs"] == 2
    assert "bonus_packs" not in notice(late).detail


def test_removal_and_finishing_can_run_again_safely(user, monkeypatch):
    card_set = published(user)
    buyer = make_user()
    billing.grant_bundle(buyer, "web", "payment-1", "credits_125")
    for _ in range(2):
        packs.open_pack_with_stars(buyer, card_set, uuid4(), 50000)
    removal = remove_set(card_set, REASON)
    assert remove_set(card_set, "Another reason").pk == removal.pk

    monkeypatch.setattr("cards.removal.BATCH_SIZE", 1)
    assert finish_pending_removals() == (1, 0)
    assert not finish_removal(removal)
    assert finish_pending_removals() == (0, 0)
    assert units(buyer) == 125000
    assert Notification.objects.filter(kind=Notification.Kind.SET_REMOVED).count() == 2
    assert not PackOpening.objects.filter(card_set=card_set, refunded_at__isnull=True).exists()

    assert send_notice_emails() == (2, 0)
    assert send_notice_emails() == (0, 0)
    assert sorted(m.to[0] for m in mail.outbox) == sorted([user.email, buyer.email])
    buyer_email = next(m for m in mail.outbox if m.to == [buyer.email])
    assert "You have 100 tickets back" in buyer_email.body
    assert REASON not in buyer_email.body


def test_removal_needs_a_reason_and_closes_the_set_to_packs(user):
    card_set = published(user)
    with pytest.raises(RemovalError):
        remove_set(card_set, "  ")
    assert not SetRemoval.objects.exists()
    remove_set(card_set, REASON)
    card_set.refresh_from_db()
    with pytest.raises(packs.PackError):
        packs.open_free_pack(make_user(), card_set)


def test_creator_stats_drop_reversed_rewards(user):
    card_set = published(user)
    keep = published(user)
    buyer = make_user()
    billing.grant_bundle(buyer, "web", "payment-1", "credits_125")
    packs.open_pack_with_stars(buyer, card_set, uuid4(), 50000)
    packs.open_pack_with_stars(buyer, keep, uuid4(), 50000)
    subscribe(user)
    finish_removal(remove_set(card_set, REASON))
    details = creator_stats(user)["details"]
    assert details["stars_earned_units"] == 10000
    row = next(row for row in details["sets"] if row["id"] == str(card_set.pk))
    assert row["stars_earned_units"] == 0


def test_notice_shows_without_actor_link_or_art(auth_client, user):
    card_set = published(user)
    CardSet.objects.filter(pk=card_set.pk).update(render_pack_key="renders/pack.webp")
    finish_removal(remove_set(card_set, REASON))
    body = auth_client.get(reverse("social:notifications")).json()
    row = body["results"][0]
    assert body["unread"] == 1
    assert row["kind"] == "set_removed"
    assert row["actor"] is None
    assert row["set_title"] == card_set.title
    assert row["set_slug"] is None and row["set_pack_image"] is None
    assert row["detail"]["reason"] == REASON
    assert row["detail"]["units_per_star"] == 1000


def test_admin_removal_needs_a_superuser_and_a_reason(client, user):
    card_set = published(user)
    staff = make_user(is_staff=True)
    route = reverse("admin:cards_cardset_changelist")
    form = {"action": "remove_for_violation", "_selected_action": [str(card_set.pk)]}
    client.force_login(staff)
    client.post(route, {**form, "confirm": "yes", "reason": REASON})
    assert not SetRemoval.objects.exists()
    admin = make_user(is_staff=True, is_superuser=True)
    client.force_login(admin)
    response = client.post(route, form)
    assert b"shown to the creator" in response.content
    client.post(route, {**form, "confirm": "yes", "reason": REASON})
    removal = SetRemoval.objects.get()
    assert (removal.reason, removal.removed_by) == (REASON, admin)


@pytest.mark.django_db(transaction=True)
def test_removal_waits_for_a_pack_that_is_already_opening(monkeypatch):
    creator = make_user()
    card_set = published(creator)
    buyer = make_user()
    billing.grant_bundle(buyer, "web", "payment-1", "credits_125")
    locked, release = threading.Event(), threading.Event()
    original = packs._open

    def slow_open(*args, **kwargs):
        locked.set()
        release.wait(5)
        return original(*args, **kwargs)

    def buy():
        try:
            packs.open_pack_with_stars(buyer, card_set, uuid4(), 50000)
        finally:
            connection.close()

    def remove():
        try:
            remove_set(card_set, REASON)
        finally:
            connection.close()

    monkeypatch.setattr(packs, "_open", slow_open)
    thread = threading.Thread(target=buy)
    thread.start()
    assert locked.wait(5)
    remover = threading.Thread(target=remove)
    remover.start()
    remover.join(0.5)
    assert remover.is_alive()
    release.set()
    thread.join(5)
    remover.join(5)
    assert PackOpening.objects.filter(card_set=card_set).count() == 1
    assert not OwnedCard.objects.filter(card__card_set=card_set).exists()
    finish_pending_removals()
    assert units(buyer) == 125000
    assert units(creator) == 0


def test_one_stuck_removal_or_email_does_not_hold_up_the_others(user):
    stuck = published(make_user())
    card_set = published(user)
    buyer = make_user()
    billing.grant_bundle(buyer, "web", "payment-1", "credits_125")
    packs.open_pack_with_stars(buyer, card_set, uuid4(), 50000)
    stuck_removal = remove_set(stuck, REASON)
    remove_set(card_set, REASON)
    real = finish_removal

    def finish(removal):
        if removal.pk == stuck_removal.pk:
            raise RuntimeError("stuck")
        return real(removal)

    with patch("cards.removal.finish_removal", side_effect=finish):
        assert finish_pending_removals() == (1, 1)
    assert units(buyer) == 125000

    real_send = mail.send_mail

    def send(*args, recipient_list, **kwargs):
        if recipient_list == [buyer.email]:
            raise OSError("mailbox unavailable")
        return real_send(*args, recipient_list=recipient_list, **kwargs)

    with patch("accounts.emails.send_mail", side_effect=send):
        assert send_notice_emails() == (1, 1)
    assert [m.to for m in mail.outbox] == [[user.email]]
    assert send_notice_emails() == (1, 0)
    assert len(mail.outbox) == 2
