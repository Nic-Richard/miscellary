from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.contrib.admin.models import LogEntry
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.lifecycle import delete_account
from accounts.supporter import supporter_tier
from billing import actions
from billing.grants import (
    _add_month,
    grant_supporter,
    grant_tickets,
    refresh_all_complimentary,
    refresh_complimentary,
    revoke_supporter,
)
from billing.models import (
    ComplimentarySupporter,
    StarBalance,
    StarEntry,
    StarGrant,
    SubscriptionPeriod,
    TicketGrant,
)
from billing.tests.test_billing import published, subscribe
from conftest import make_user
from packs import actions as packs

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def enabled(settings):
    settings.MONETIZATION_ENABLED = True


def test_ticket_grants_are_audited_idempotent_and_not_payments(user):
    reference = uuid4()
    staff = make_user(is_staff=True)
    grant = grant_tickets(user, 10000, "Play review", reference, actor=staff)
    assert grant_tickets(user, 10000, "Play review", reference).pk == grant.pk
    assert StarBalance.objects.get(user=user).units == 10000000
    assert grant.entry.kind == StarEntry.Kind.GIFT
    assert grant.granted_by == staff
    assert not StarGrant.objects.exists()
    with pytest.raises(actions.BillingError, match="different ticket grant"):
        grant_tickets(make_user(), 10000, "Play review", reference)
    with pytest.raises(actions.BillingError, match="different ticket grant"):
        grant_tickets(user, 1, "Play review", reference)
    for tickets in (0, -1, True, 1.5, 1000001):
        with pytest.raises(actions.BillingError):
            grant_tickets(user, tickets, "Play review", uuid4())
    with pytest.raises(actions.BillingError, match="staff"):
        grant_tickets(user, 1, "Play review", uuid4(), actor=make_user())


def test_complimentary_access_unlocks_supporter_and_monthly_perks(user, auth_client):
    grant = grant_supporter(user, "Play review", uuid4())
    with patch("billing.actions.alerts.send") as alert:
        body = auth_client.get(reverse("billing:membership")).json()
    assert not alert.called
    sub = body["subscription"]
    assert sub["active"] and sub["complimentary"]
    assert sub["provider"] == "complimentary"
    assert sub["paid_through"] is None and not sub["auto_renews"]
    assert not sub["management_available"] and not sub["checkout_available"]
    assert sub["bonus_packs_remaining"] == 10
    assert body["star_units"] == 100000
    assert body["publishing"]["limit"] == 10
    assert auth_client.get(reverse("billing:creator-stats")).json()["advanced"]
    user.profile.refresh_from_db()
    assert supporter_tier(user) == "common"
    assert user.profile.supporter_months == 1
    period = actions.active_period(user)
    card_set = published(make_user())
    key = uuid4()
    first = packs.open_bonus_pack(user, card_set, key)
    assert packs.open_bonus_pack(user, card_set, key).pk == first.pk
    period.refresh_from_db()
    assert period.bonus_packs_remaining == 9 and period.grant is None
    assert actions.active_period(user).pk == period.pk
    assert StarBalance.objects.get(user=user).units == 100000
    assert not StarGrant.objects.exists()
    with patch("django.utils.timezone.now", return_value=period.ends_at):
        assert actions.active_period(user) is None
        assert refresh_all_complimentary() == (1, 0)
        new_period = actions.active_period(user)
        assert new_period.pk != period.pk and new_period.bonus_packs_remaining == 10
        assert new_period.starts_at == period.ends_at == _add_month(grant.created_at)
        assert refresh_all_complimentary() == (0, 0)
    assert StarBalance.objects.get(user=user).units == 200000
    assert grant_supporter(user, "Play review", grant.pk).pk == grant.pk


def test_paid_membership_remains_visible_and_managed_normally(user, auth_client):
    gift = grant_supporter(user, "Play review", uuid4())
    paid = subscribe(user)
    assert actions.active_period(user).pk == paid.pk
    body = auth_client.get(reverse("billing:membership")).json()
    assert not body["subscription"]["complimentary"]
    assert body["subscription"]["provider"] == "web"
    revoke_supporter(gift)
    assert actions.active_period(user).pk == paid.pk


def test_expiry_revocation_closure_and_disabled_features(user, settings):
    expires = timezone.now() + timedelta(days=1)
    grant = grant_supporter(user, "Review", uuid4(), expires_at=expires)
    assert actions.active_period(user).ends_at == expires
    with patch("django.utils.timezone.now", return_value=expires):
        assert actions.active_period(user) is None
    revoke_supporter(grant)
    assert actions.active_period(user) is None
    user.profile.refresh_from_db()
    assert supporter_tier(user) is None
    grant = grant_supporter(user, "Permanent review", uuid4())
    settings.MONETIZATION_ENABLED = False
    assert actions.active_period(user) is None
    settings.MONETIZATION_ENABLED = True
    delete_account(user)
    assert actions.active_period(user) is None
    with pytest.raises(actions.BillingError, match="closed"):
        grant_tickets(user, 1, "Closed", uuid4())
    with pytest.raises(actions.BillingError, match="closed"):
        grant_supporter(user, "Closed", uuid4())


def test_command_replays_safely_and_rolls_back_invalid_ticket_grant(user):
    args = [user.email, "--reference", str(uuid4()), "--reason", "Play review", "--supporter"]
    with pytest.raises(CommandError):
        call_command("grant_account_access", *args, "--tickets", "1000001", stdout=StringIO())
    assert not ComplimentarySupporter.objects.exists()
    call_command("grant_account_access", *args, "--tickets", "10000", stdout=StringIO())
    call_command("grant_account_access", *args, "--tickets", "10000", stdout=StringIO())
    assert ComplimentarySupporter.objects.count() == 1
    assert TicketGrant.objects.count() == 2
    assert StarBalance.objects.get(user=user).units == 10100000


def test_admin_grants_require_permission_and_capture_operator(client, user):
    route = reverse("admin:billing_ticketgrant_add")
    client.force_login(user)
    assert client.get(route).status_code == 302
    staff = make_user(is_staff=True)
    client.force_login(staff)
    assert client.get(route).status_code == 403
    staff.is_superuser = True
    staff.save()
    response = client.post(
        route,
        {"id": str(uuid4()), "user": str(user.pk), "tickets": 250, "reason": "Support credit"},
    )
    assert response.status_code == 302
    grant = TicketGrant.objects.get(user=user)
    assert grant.granted_by == staff and StarBalance.objects.get(user=user).units == 250000
    assert LogEntry.objects.filter(user=staff, object_id=str(grant.pk)).exists()
    route = reverse("admin:billing_complimentarysupporter_add")
    response = client.post(
        route,
        {"user": str(user.pk), "reason": "Reviewer access", "expires_at_0": "", "expires_at_1": ""},
    )
    assert response.status_code == 302
    assert ComplimentarySupporter.objects.get(user=user).granted_by == staff
    response = client.post(route, {"user": str(user.pk), "reason": "Duplicate"})
    assert response.status_code == 200
    assert ComplimentarySupporter.objects.filter(user=user).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_ticket_and_monthly_grants_are_applied_once():
    user = make_user()
    reference = uuid4()
    barrier = Barrier(3)

    def run(fn):
        try:
            barrier.wait()
            return fn()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(run, [lambda: grant_tickets(user, 10000, "Play review", reference)] * 3))
    assert StarBalance.objects.get(user=user).units == 10000000
    assert TicketGrant.objects.count() == 1
    grant = grant_supporter(user, "Play review", uuid4())
    assert StarBalance.objects.get(user=user).units == 10100000
    due = _add_month(grant.created_at)
    with ThreadPoolExecutor(max_workers=3) as pool:
        started = list(pool.map(run, [lambda: refresh_complimentary(grant, due)] * 3))
    assert sorted(started) == [0, 0, 1]
    assert SubscriptionPeriod.objects.filter(subscription__user=user).count() == 2
    assert StarBalance.objects.get(user=user).units == 10200000
    assert TicketGrant.objects.count() == 3


def test_revoke_admin_action_preserves_tickets(client, user):
    staff = make_user(is_staff=True, is_superuser=True)
    grant = grant_supporter(user, "Reviewer", uuid4(), actor=staff)
    client.force_login(staff)
    response = client.post(
        reverse("admin:billing_complimentarysupporter_changelist"),
        {
            "action": "revoke_access",
            "_selected_action": [str(grant.pk)],
        },
    )
    assert response.status_code == 302
    assert actions.active_period(user) is None
    assert StarBalance.objects.get(user=user).units == 100000
    assert LogEntry.objects.filter(user=staff, object_id=str(grant.pk)).exists()


def test_membership_patch_cannot_grant_tickets_or_supporter(auth_client, user):
    response = auth_client.patch(
        reverse("billing:membership"),
        {
            "star_units": 10000000,
            "complimentary": True,
            "subscription": {"active": True, "provider": "complimentary"},
        },
        format="json",
    )
    assert response.status_code == 200
    assert not response.json()["subscription"]["active"]
    assert response.json()["star_units"] == 0
    assert not ComplimentarySupporter.objects.exists()
    assert not TicketGrant.objects.exists()


def supporter_marks(user):
    """Every place a supporter mark shows, as an outsider sees it."""
    from lounge.tests.test_lounge import client_for, payload

    user = type(user).objects.get(pk=user.pk)
    viewer = APIClient()
    profile = viewer.get(reverse("social:profile", args=[user.username])).json()
    summary = viewer.get(reverse("social:summary", args=[user.username])).json()
    status = client_for(user).get(reverse("social:status")).json()
    post = client_for(user).post(reverse("lounge:feed"), payload(), format="json").json()
    return {
        "emblem": profile["supporter_tier"],
        "badge": profile["badge_style"],
        "label": profile["subscriber_badge"],
        "profile ring": profile["ring_style"],
        "hover ring": summary["ring_style"],
        "old hover ring": summary["badge_style"],
        "status ring": status["ring_style"],
        "lounge ring": post["author_badge"],
    }


def test_complimentary_marks_agree_everywhere_and_viewing_writes_nothing(user, settings):
    settings.LOUNGE_ENABLED = True
    grant = grant_supporter(user, "Reviewer", uuid4())
    tickets = TicketGrant.objects.count()
    with CaptureQueriesContext(connection) as queries:
        APIClient().get(reverse("social:profile", args=[user.username]))
    assert not any("FOR UPDATE" in q["sql"] for q in queries.captured_queries)
    assert supporter_marks(user) == {
        "emblem": "common",
        "badge": "gold-foil",
        "label": True,
        "profile ring": "gold-foil",
        "hover ring": "gold-foil",
        "old hover ring": "gold-foil",
        "status ring": "gold-foil",
        "lounge ring": "gold-foil",
    }
    assert TicketGrant.objects.count() == tickets

    revoke_supporter(grant)
    marks = supporter_marks(user)
    assert not marks.pop("label")
    assert set(marks.values()) == {None}
    assert actions.active_period(user) is None
    assert StarBalance.objects.get(user=user).units == 100000


def test_complimentary_months_wait_for_paid_ones_and_never_overlap(user):
    paid = subscribe(user)
    grant_supporter(user, "Reviewer", uuid4())
    assert StarBalance.objects.get(user=user).units == 100000
    assert actions.active_period(user).pk == paid.pk
    assert not SubscriptionPeriod.objects.filter(subscription__provider="complimentary").exists()
    with patch("django.utils.timezone.now", return_value=paid.ends_at):
        assert refresh_all_complimentary() == (1, 0)
        month = actions.active_period(user)
    assert month.subscription.provider == "complimentary"
    assert month.starts_at == paid.ends_at and month.ends_at == _add_month(paid.ends_at)
    assert StarBalance.objects.get(user=user).units == 200000


def test_months_run_from_the_grant_date_and_missed_ones_catch_up(user):
    with patch("django.utils.timezone.now", return_value=timezone.now().replace(day=28)):
        grant = grant_supporter(user, "Reviewer", uuid4())
    first = actions.active_period(user, grant.created_at)
    assert first.ends_at == _add_month(grant.created_at)
    assert refresh_complimentary(grant, first.ends_at - timedelta(seconds=1)) == 0
    assert StarBalance.objects.get(user=user).units == 100000
    later = _add_month(_add_month(_add_month(first.ends_at)))
    assert refresh_complimentary(grant, later) == 4
    assert StarBalance.objects.get(user=user).units == 500000
    user.profile.refresh_from_db()
    assert user.profile.supporter_months == 5 and supporter_tier(user) == "uncommon"


def test_months_pass_without_tickets_while_payments_are_off(user, settings):
    settings.MONETIZATION_ENABLED = False
    grant = grant_supporter(user, "Early reviewer", uuid4())
    later = _add_month(_add_month(grant.created_at))
    assert refresh_complimentary(grant, later) == 2
    assert not StarBalance.objects.filter(user=user, units__gt=0).exists()
    packs_left = SubscriptionPeriod.objects.filter(subscription__user=user).values_list(
        "bonus_packs_remaining", flat=True
    )
    assert set(packs_left) == {0}
    settings.MONETIZATION_ENABLED = True
    assert refresh_complimentary(grant, later) == 0
    assert refresh_complimentary(grant, _add_month(later)) == 1
    assert StarBalance.objects.get(user=user).units == 100000


def test_one_failing_grant_does_not_hold_up_the_others(user):
    stuck = grant_supporter(make_user(), "Reviewer", uuid4())
    grant = grant_supporter(user, "Reviewer", uuid4())
    real = refresh_complimentary

    def refresh(target, now=None):
        if target.pk == stuck.pk:
            raise RuntimeError("stuck")
        return real(target, now)

    due = _add_month(grant.created_at)
    with (
        patch("billing.grants.refresh_complimentary", side_effect=refresh),
        patch("django.utils.timezone.now", return_value=due),
    ):
        assert refresh_all_complimentary() == (1, 1)
    assert StarBalance.objects.get(user=user).units == 200000


def test_grants_from_before_scheduled_months_get_no_backlog(user):
    from importlib import import_module

    from django.apps import apps

    grant = grant_supporter(user, "Early reviewer", uuid4())
    SubscriptionPeriod.objects.filter(subscription__user=user).delete()
    ComplimentarySupporter.objects.filter(pk=grant.pk).update(
        created_at=grant.created_at - timedelta(days=120)
    )
    import_module("billing.migrations.0010_complimentary_catch_up").start_here(apps, None)

    assert refresh_complimentary(grant) == 1
    assert StarBalance.objects.get(user=user).units == 200000


def test_membership_shows_when_the_next_complimentary_month_starts(user, auth_client):
    grant_supporter(user, "Reviewer", uuid4())
    sub = auth_client.get(reverse("billing:membership")).json()["subscription"]
    assert sub["next_month_at"] and sub["complimentary_until"] is None
    month = actions.active_period(user)
    assert sub["next_month_at"].startswith(month.ends_at.date().isoformat())
    other = make_user()
    grant_supporter(other, "Short", uuid4(), expires_at=timezone.now() + timedelta(days=3))
    client = APIClient()
    client.force_authenticate(other)
    sub = client.get(reverse("billing:membership")).json()["subscription"]
    assert sub["next_month_at"] is None and sub["complimentary_until"]


def test_months_from_the_31st_come_back_to_the_31st():
    start = timezone.now().replace(year=2027, month=1, day=31)
    february = _add_month(start, start)
    assert (february.month, february.day) == (2, 28)
    march = _add_month(february, start)
    assert (march.month, march.day) == (3, 31)


def test_background_jobs_keep_running_when_one_fails():
    jobs = "common.management.commands.run_background_jobs"
    err = StringIO()
    with (
        patch(f"{jobs}.finish_pending_removals", side_effect=RuntimeError("stuck")),
        patch(f"{jobs}.refresh_all_complimentary", return_value=(2, 0)) as months,
        patch(f"{jobs}.time.sleep", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        call_command("run_background_jobs", "--watch", stdout=StringIO(), stderr=err)
    assert months.called
    assert "Set removals will retry (RuntimeError)." in err.getvalue()
