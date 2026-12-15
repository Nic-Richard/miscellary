import secrets
import uuid

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Upper
from django.utils import timezone
from django.utils.text import slugify
from pgvector.django import HalfVectorField, HnswIndex

from uploads.models import Image

from .identity import (
    BINDER_COLOUR_CHOICES,
    EMBLEM_LAYOUT_CHOICES,
    EMBLEM_SHAPE_CHOICES,
    EMBLEM_STYLE_CHOICES,
    EMBLEM_TEXT_CHOICES,
    MARK_CHOICES,
    PACK_COLOUR_CHOICES,
    PACK_FINISH_CHOICES,
    PACK_SIZE_DEFAULT,
    PACK_SIZE_MAX,
    PACK_SIZE_MIN,
    PACK_SUBTITLE_MAX_LENGTH,
    SCALE_MAX,
    SCALE_MIN,
    SET_CODE_LENGTH,
    SET_SUFFIX_LENGTH,
    printed_set_code,
)
from .packlayers import default_stack
from .rarity import RARITY_CHOICES
from .tags import TAG_LABEL_MAX, TAG_SLUG_MAX


class PublishedCardError(ValidationError):
    """Raised when anything tries to change a card in a published set."""


EMBEDDING_DIMENSIONS = 512


def embedding_index(name: str) -> HnswIndex:
    return HnswIndex(
        name=name, fields=["embedding"], m=16, ef_construction=64, opclasses=["halfvec_cosine_ops"]
    )


class CardSet(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        DELETED = "deleted", "Deleted by creator"
        REMOVED = "removed", "Removed by platform"
        HIDDEN = "hidden", "Hidden for review"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_sets"
    )
    title = models.CharField(max_length=80)
    slug = models.SlugField(max_length=60, unique=True, blank=True)
    description = models.TextField(max_length=600, blank=True)
    cover = models.ForeignKey(
        Image, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    mark = models.CharField(max_length=20, choices=MARK_CHOICES, blank=True)
    set_code = models.CharField(max_length=SET_CODE_LENGTH, blank=True)
    set_code_suffix = models.CharField(max_length=SET_SUFFIX_LENGTH, blank=True)
    pack_colour = models.CharField(max_length=20, choices=PACK_COLOUR_CHOICES, blank=True)
    binder_colour = models.CharField(max_length=20, choices=BINDER_COLOUR_CHOICES, blank=True)
    pack_finish = models.CharField(max_length=20, choices=PACK_FINISH_CHOICES, blank=True)
    pack_layers = models.JSONField(default=default_stack, blank=True)
    emblem_layout = models.CharField(max_length=20, choices=EMBLEM_LAYOUT_CHOICES, blank=True)
    pack_subtitle = models.CharField(max_length=PACK_SUBTITLE_MAX_LENGTH, blank=True)
    pack_text = models.JSONField(default=list, blank=True)
    emblem_shape = models.CharField(max_length=20, choices=EMBLEM_SHAPE_CHOICES, blank=True)
    emblem_style = models.CharField(max_length=20, choices=EMBLEM_STYLE_CHOICES, blank=True)
    emblem_text = models.CharField(max_length=20, choices=EMBLEM_TEXT_CHOICES, blank=True)
    emblem_type_scale = models.PositiveSmallIntegerField(
        default=100, validators=[MinValueValidator(SCALE_MIN), MaxValueValidator(SCALE_MAX)]
    )
    mark_scale = models.PositiveSmallIntegerField(
        default=100, validators=[MinValueValidator(SCALE_MIN), MaxValueValidator(SCALE_MAX)]
    )
    pack_size = models.PositiveSmallIntegerField(
        default=PACK_SIZE_DEFAULT,
        validators=[MinValueValidator(PACK_SIZE_MIN), MaxValueValidator(PACK_SIZE_MAX)],
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    render_back_signature = models.CharField(max_length=64, blank=True)
    render_back_key = models.CharField(max_length=255, blank=True)
    render_pack_signature = models.CharField(max_length=64, blank=True)
    render_pack_key = models.CharField(max_length=255, blank=True)
    # Kept up to date by the database, so word search reads an index instead of every row.
    search_vector = models.GeneratedField(
        expression=SearchVector("title", weight="A", config="english")
        + SearchVector("description", weight="B", config="english"),
        output_field=SearchVectorField(),
        db_persist=True,
    )
    # Meaning vectors for search, only on rows people can find; empty otherwise.
    embedding = HalfVectorField(dimensions=EMBEDDING_DIMENSIONS, null=True, blank=True)
    embedding_hash = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            embedding_index("cardset_embedding_idx"),
            GinIndex(fields=["search_vector"], name="cardset_search_idx"),
            # Django's icontains compares UPPER(title), so the trigram index is on that.
            GinIndex(OpClass(Upper("title"), name="gin_trgm_ops"), name="cardset_title_trgm_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["set_code", "set_code_suffix"],
                condition=~models.Q(set_code_suffix=""),
                name="unique_printed_set_code",
            )
        ]

    def __str__(self) -> str:
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = f"{slugify(self.title)[:48] or 'set'}-{secrets.token_hex(3)}"
        if not self._state.adding:
            current = CardSet.objects.get(pk=self.pk)
            if current.status != self.Status.DRAFT:
                update_fields = kwargs.get("update_fields")
                requested = set(update_fields) if update_fields is not None else None
                allowed_statuses = {
                    self.Status.PUBLISHED: {
                        self.Status.PUBLISHED,
                        self.Status.DELETED,
                        self.Status.REMOVED,
                        self.Status.HIDDEN,
                    },
                    # Only moderators restore a hidden set; creators can't delete it during review.
                    self.Status.HIDDEN: {
                        self.Status.HIDDEN,
                        self.Status.PUBLISHED,
                        self.Status.REMOVED,
                    },
                    self.Status.DELETED: {self.Status.DELETED, self.Status.REMOVED},
                    self.Status.REMOVED: {self.Status.REMOVED},
                }
                status_requested = requested is None or "status" in requested
                if status_requested and self.status not in allowed_statuses[current.status]:
                    raise PublishedCardError("Published set lifecycle can't be reversed.")
                mutable = {
                    "status",
                    "deleted_at",
                    "render_back_signature",
                    "render_back_key",
                    "render_pack_signature",
                    "render_pack_key",
                }
                changed = [
                    field.attname
                    for field in self._meta.concrete_fields
                    if field.attname not in mutable
                    and (requested is None or field.name in requested or field.attname in requested)
                    and getattr(self, field.attname) != getattr(current, field.attname)
                ]
                if changed:
                    raise PublishedCardError(
                        f"Published sets can't be changed ({', '.join(changed)})."
                    )
        super().save(*args, **kwargs)

    @property
    def printed_code(self) -> str:
        return printed_set_code(self.set_code, self.set_code_suffix)

    @property
    def is_draft(self) -> bool:
        return self.status == self.Status.DRAFT

    @property
    def is_published(self) -> bool:
        return self.status == self.Status.PUBLISHED

    def soft_delete(self, removed_by_platform: bool = False) -> None:
        self.status = self.Status.REMOVED if removed_by_platform else self.Status.DELETED
        self.deleted_at = timezone.now()
        self.save(update_fields=["status", "deleted_at"])


class SetRemoval(models.Model):
    """A platform removal for a Terms violation. The reason is shown to the creator."""

    card_set = models.OneToOneField(CardSet, on_delete=models.CASCADE, related_name="removal")
    reason = models.CharField(max_length=500)
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    moderator = models.CharField(max_length=100, blank=True)
    # Copies lost and trades cancelled per collector, counted before the copies are deleted.
    affected = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"Removal<{self.card_set_id}>"


class CardDefinition(models.Model):
    """The source card inside a set. Owned copies are stored separately.

    Once the set is published the fields in FROZEN_FIELDS can't change: save()
    and delete() refuse, regardless of which view or script is calling.
    """

    FROZEN_FIELDS = (
        "card_set_id",
        "image_id",
        "title",
        "rarity",
        "description",
        "printed_text",
        "template_key",
        "template_version",
        "template_config",
        "position",
        "set_total",
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    card_set = models.ForeignKey(CardSet, on_delete=models.CASCADE, related_name="cards")
    image = models.ForeignKey(Image, on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=60)
    rarity = models.CharField(max_length=10, choices=RARITY_CHOICES)
    description = models.TextField(max_length=600, blank=True)
    printed_text = models.TextField(max_length=220, blank=True)
    template_key = models.CharField(max_length=30)
    template_version = models.PositiveSmallIntegerField()
    template_config = models.JSONField(default=dict, blank=True)
    position = models.PositiveIntegerField(default=0)
    set_total = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    render_signature = models.CharField(max_length=64, blank=True)
    render_front_thumbnail_key = models.CharField(max_length=255, blank=True)
    render_front_key = models.CharField(max_length=255, blank=True)
    render_flat_thumbnail_key = models.CharField(max_length=255, blank=True)
    render_mask_thumbnail_key = models.CharField(max_length=255, blank=True)
    render_mask_key = models.CharField(max_length=255, blank=True)
    search_vector = models.GeneratedField(
        expression=SearchVector("title", weight="A", config="english")
        + SearchVector("description", weight="B", config="english"),
        output_field=SearchVectorField(),
        db_persist=True,
    )
    embedding = HalfVectorField(dimensions=EMBEDDING_DIMENSIONS, null=True, blank=True)
    embedding_hash = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["position", "created_at"]
        indexes = [
            embedding_index("carddef_embedding_idx"),
            GinIndex(fields=["search_vector"], name="carddef_search_idx"),
            GinIndex(OpClass(Upper("title"), name="gin_trgm_ops"), name="carddef_title_trgm_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.rarity})"

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self._is_locked():
                raise PublishedCardError("Cards can't be added to a published set.")
        elif self._is_locked():
            current = CardDefinition.objects.values(*self.FROZEN_FIELDS).get(pk=self.pk)
            changed = [f for f in self.FROZEN_FIELDS if getattr(self, f) != current[f]]
            if changed:
                raise PublishedCardError(
                    f"Published cards can't be changed ({', '.join(changed)})."
                )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self._is_locked():
            raise PublishedCardError("Published cards can't be deleted.")
        return super().delete(*args, **kwargs)

    def _is_locked(self) -> bool:
        set_ids = {self.card_set_id}
        if not self._state.adding:
            current = (
                CardDefinition.objects.filter(pk=self.pk)
                .values_list("card_set_id", flat=True)
                .first()
            )
            if current is not None:
                set_ids.add(current)
        return CardSet.objects.filter(id__in=set_ids).exclude(status=CardSet.Status.DRAFT).exists()


class Tag(models.Model):
    """A discovery keyword shared by every set and card that uses it.

    The slug is the identity, so casing and spacing never split one subject into
    several tags. The label keeps the first spelling anyone wrote.
    """

    slug = models.SlugField(max_length=TAG_SLUG_MAX, unique=True)
    label = models.CharField(max_length=TAG_LABEL_MAX)
    canonical = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="synonyms"
    )
    embedding = HalfVectorField(dimensions=EMBEDDING_DIMENSIONS, null=True, blank=True)
    embedding_hash = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["slug"]
        indexes = [embedding_index("tag_embedding_idx")]

    def __str__(self) -> str:
        return self.slug


class TagMergeSuggestion(models.Model):
    """Two tags whose meanings look the same, waiting for a person to merge or dismiss them."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        MERGED = "merged", "Merged"
        DISMISSED = "dismissed", "Dismissed"

    tag = models.ForeignKey(Tag, on_delete=models.CASCADE, related_name="+")
    into = models.ForeignKey(Tag, on_delete=models.CASCADE, related_name="+")
    similarity = models.FloatField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    alerted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-similarity"]
        constraints = [
            models.UniqueConstraint(fields=["tag", "into"], name="one_suggestion_per_pair")
        ]

    def __str__(self) -> str:
        return f"{self.tag} → {self.into}"


class SetTag(models.Model):
    """Tags stay editable after publication: they are how a set is found, not
    part of the frozen snapshot a collector's copies render from."""

    card_set = models.ForeignKey(CardSet, on_delete=models.CASCADE, related_name="set_tags")
    tag = models.ForeignKey(Tag, on_delete=models.CASCADE, related_name="set_tags")
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position"]
        constraints = [models.UniqueConstraint(fields=["card_set", "tag"], name="one_tag_per_set")]

    def __str__(self) -> str:
        return f"{self.card_set} #{self.tag}"


class CardTag(models.Model):
    card = models.ForeignKey(CardDefinition, on_delete=models.CASCADE, related_name="card_tags")
    tag = models.ForeignKey(Tag, on_delete=models.CASCADE, related_name="card_tags")
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position"]
        constraints = [models.UniqueConstraint(fields=["card", "tag"], name="one_tag_per_card")]

    def __str__(self) -> str:
        return f"{self.card} #{self.tag}"
