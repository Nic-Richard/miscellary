import uuid

from django.conf import settings
from django.db import models

from cards.models import CardDefinition, CardSet
from packs.models import OwnedCard

SHOWCASE_SLOTS = 40
# Supporters get a second binder's worth of sleeves; extras stay saved if they lapse.
SUPPORTER_SHOWCASE_SLOTS = 80
COMMENT_MAX = 1000


class Follow(models.Model):
    follower = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="following"
    )
    following = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="followers"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["follower", "following"], name="follow_once"),
            models.CheckConstraint(
                condition=~models.Q(follower=models.F("following")), name="no_self_follow"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.follower} follows {self.following}"


class SetFollow(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="set_follows"
    )
    card_set = models.ForeignKey(CardSet, on_delete=models.CASCADE, related_name="set_followers")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["user", "card_set"], name="follow_set_once")]
        indexes = [models.Index(fields=["user", "created_at"])]

    def __str__(self) -> str:
        return f"{self.user} follows {self.card_set}"


class Reaction(models.Model):
    """A like on a set or a card. Exactly one target is set."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reactions"
    )
    card_set = models.ForeignKey(
        CardSet, null=True, blank=True, on_delete=models.CASCADE, related_name="reactions"
    )
    card = models.ForeignKey(
        CardDefinition, null=True, blank=True, on_delete=models.CASCADE, related_name="reactions"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "card_set"], name="one_reaction_per_set"),
            models.UniqueConstraint(fields=["user", "card"], name="one_reaction_per_card"),
            models.CheckConstraint(
                condition=(
                    models.Q(card_set__isnull=False, card__isnull=True)
                    | models.Q(card_set__isnull=True, card__isnull=False)
                ),
                name="reaction_has_one_target",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user} likes {self.card_set or self.card}"


class ShowcaseSlot(models.Model):
    """Cards a user pins to the personal binder on their profile. A slot only
    counts while they still own the card."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="showcase"
    )
    position = models.PositiveSmallIntegerField()
    owned_card = models.ForeignKey(OwnedCard, on_delete=models.CASCADE, related_name="+")

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["user", "position"], name="one_card_per_slot"),
            models.UniqueConstraint(fields=["user", "owned_card"], name="card_showcased_once"),
        ]

    def __str__(self) -> str:
        return f"{self.user} slot {self.position}"


class Comment(models.Model):
    """A set comment with one level of replies and soft deletion for parent comments."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    card_set = models.ForeignKey(CardSet, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="comments"
    )
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="replies"
    )
    body = models.TextField(max_length=COMMENT_MAX)
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["card_set", "created_at"])]

    def __str__(self) -> str:
        return f"{self.author} on {self.card_set}"

    @property
    def removed(self) -> bool:
        return self.deleted_at is not None


class Block(models.Model):
    """Blocking works across the app and in both directions; the blocked person isn't told."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="blocks"
    )
    blocked = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="blocked_by"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "blocked"], name="one_block"),
            models.CheckConstraint(
                condition=~models.Q(user=models.F("blocked")), name="no_self_block"
            ),
        ]

    def __str__(self) -> str:
        return f"Block<{self.user_id}:{self.blocked_id}>"


class Report(models.Model):
    class Reason(models.TextChoices):
        EXPLICIT = "explicit", "Explicit or adult content"
        REAL_PERSON = "real_person", "Inappropriate use of a real person"
        STOLEN = "stolen", "Stolen photo or content"
        HARASSMENT = "harassment", "Harassment or abuse"
        SPAM = "spam", "Spam"
        OTHER = "other", "Something else"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        RESOLVED = "resolved", "Resolved"
        DISMISSED = "dismissed", "Dismissed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reports_made"
    )
    card_set = models.ForeignKey(
        CardSet, null=True, blank=True, on_delete=models.SET_NULL, related_name="reports"
    )
    card = models.ForeignKey(
        CardDefinition, null=True, blank=True, on_delete=models.SET_NULL, related_name="reports"
    )
    comment = models.ForeignKey(
        "Comment", null=True, blank=True, on_delete=models.SET_NULL, related_name="reports"
    )
    reported_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reports_received",
    )
    reason = models.CharField(max_length=20, choices=Reason.choices)
    lounge_post = models.ForeignKey(
        "lounge.Post", null=True, blank=True, on_delete=models.SET_NULL, related_name="reports"
    )
    lounge_reply = models.ForeignKey(
        "lounge.Reply", null=True, blank=True, on_delete=models.SET_NULL, related_name="reports"
    )
    details = models.TextField(max_length=1000, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.reason} report by {self.reporter}"


class Feedback(models.Model):
    """A bug report or suggestion about Miscellary itself, rather than someone's content."""

    class Kind(models.TextChoices):
        BUG = "bug", "Something isn't working"
        IDEA = "idea", "An idea or suggestion"
        ACCOUNT = "account", "My account or tickets"
        OTHER = "other", "Something else"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="feedback"
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    message = models.TextField(max_length=2000)
    page = models.CharField(max_length=300, blank=True)
    client = models.CharField(max_length=100, blank=True)
    resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.kind} feedback from {self.user}"


class Notification(models.Model):
    """Something another collector did to your work, or to you, or a platform notice
    about your account, which has no actor.

    Kinds are limited to the things worth interrupting someone for. A set
    being published or a pack resetting is not one of them: those belong on the
    packs page, which is read when the collector chooses to look.
    """

    class Kind(models.TextChoices):
        SET_LIKE = "set_like", "Liked a set"
        CARD_LIKE = "card_like", "Liked a card"
        SET_COMMENT = "set_comment", "Commented on a set"
        COMMENT_REPLY = "comment_reply", "Replied to a comment"
        FOLLOW = "follow", "Followed you"
        LOUNGE_REPLY = "lounge_reply", "Replied in the Lounge"
        LOUNGE_MENTION = "lounge_mention", "Mentioned you in the Lounge"
        SET_REMOVED = "set_removed", "Set removed by the platform"
        SET_REVIEW = "set_review", "Set hidden for review, or restored"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    card_set = models.ForeignKey(
        CardSet, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    card = models.ForeignKey(
        CardDefinition, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    comment = models.ForeignKey(
        Comment, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    lounge_post = models.ForeignKey(
        "lounge.Post", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    lounge_reply = models.ForeignKey(
        "lounge.Reply", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    detail = models.JSONField(default=dict, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    emailed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["recipient", "read_at", "created_at"])]
        constraints = [
            # Follows have no target, so null targets must compare equal here.
            models.UniqueConstraint(
                fields=[
                    "recipient",
                    "actor",
                    "kind",
                    "card_set",
                    "card",
                    "comment",
                    "lounge_post",
                    "lounge_reply",
                ],
                condition=models.Q(read_at__isnull=True),
                nulls_distinct=False,
                name="one_unread_notification_per_target",
            )
        ]

    def __str__(self) -> str:
        return f"{self.actor} {self.kind} -> {self.recipient}"
