from dataclasses import dataclass

from django.conf import settings
from django.utils import timezone

# Months supported in total, paid or complimentary, counted across breaks, for each emblem tier.
TIERS = ((24, "legendary"), (12, "epic"), (6, "rare"), (3, "uncommon"), (1, "common"))


@dataclass(frozen=True)
class SupporterDisplay:
    tier: str | None = None
    badge: str | None = None
    ring: str | None = None


def tier_for(months: int) -> str | None:
    return next((name for least, name in TIERS if months >= least), None)


def supporter_tier(user) -> str | None:
    """The emblem shown after someone's name, or None when they aren't a visible supporter.

    Badges read the profile cache that billing.actions.sync_supporter keeps, so showing
    one never queries membership periods or writes anything."""
    profile = getattr(user, "profile", None)
    if (
        not settings.MONETIZATION_ENABLED
        or profile is None
        or not user.is_active
        or not profile.supporter_shown
        or profile.supporter_until is None
        or profile.supporter_until <= timezone.now()
    ):
        return None
    return tier_for(max(profile.supporter_months, 1))


def supporter_display(user) -> SupporterDisplay:
    """The emblem, the badge and the avatar ring, as "colour-finish" styles."""
    tier = supporter_tier(user)
    if tier is None:
        return SupporterDisplay()
    options = getattr(user, "membershipsettings", None)
    if options is None:
        return SupporterDisplay(tier, "gold-foil", "gold-foil")
    style = f"{options.badge_colour}-{options.badge_finish}"
    return SupporterDisplay(tier, style, style if options.show_ring else None)
