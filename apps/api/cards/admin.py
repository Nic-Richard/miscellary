from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.template.response import TemplateResponse
from django.utils import timezone

from . import tag_groups
from .models import CardDefinition, CardSet, SetRemoval, Tag, TagMergeSuggestion
from .removal import RemovalError, remove_set


class CardInline(admin.TabularInline):
    model = CardDefinition
    extra = 0
    fields = ["title", "rarity", "template_key", "template_version"]
    readonly_fields = ["title", "rarity", "template_key", "template_version"]


@admin.register(CardSet)
class CardSetAdmin(admin.ModelAdmin):
    list_display = ["title", "creator", "status", "published_at"]
    list_filter = ["status"]
    search_fields = ["title", "slug", "creator__username"]
    readonly_fields = ["slug", "published_at", "deleted_at"]
    inlines = [CardInline]
    actions = ["remove_for_violation"]

    @admin.action(description="Remove for Terms violation (wipes all copies)")
    def remove_for_violation(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, "Only superusers can remove sets.", messages.ERROR)
            return None
        queryset = queryset.exclude(status=CardSet.Status.DRAFT).filter(removal__isnull=True)
        reason = request.POST.get("reason", "")
        if request.POST.get("confirm") != "yes" or not reason.strip():
            return TemplateResponse(
                request,
                "admin/cards/remove_sets.html",
                {
                    **self.admin_site.each_context(request),
                    "title": "Remove sets for a Terms violation",
                    "opts": self.model._meta,
                    "sets": queryset,
                    "reason": reason,
                    "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
                },
            )
        removed = 0
        for card_set in queryset:
            try:
                remove_set(card_set, reason, removed_by=request.user)
            except RemovalError as error:
                self.message_user(request, str(error), messages.ERROR)
                return None
            self.log_change(request, card_set, "Removed for a Terms violation")
            removed += 1
        self.message_user(
            request,
            f"Removed {removed} set{'s' if removed != 1 else ''}. Refunds, notices and emails "
            "go out within a minute.",
        )
        return None


@admin.register(SetRemoval)
class SetRemovalAdmin(admin.ModelAdmin):
    list_display = ["card_set", "removed_by", "moderator", "created_at", "processed_at"]
    readonly_fields = [
        "card_set",
        "reason",
        "removed_by",
        "moderator",
        "affected",
        "created_at",
        "processed_at",
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ["slug", "label", "canonical", "created_at"]
    list_filter = [("canonical", admin.EmptyFieldListFilter)]
    search_fields = ["slug", "label"]
    autocomplete_fields = ["canonical"]

    def save_model(self, request, obj, form, change):
        # Merging goes through tag_groups so the group stays one level deep.
        into = None
        if "canonical" in form.changed_data and obj.canonical_id not in (None, obj.pk):
            into = obj.canonical
        if into or obj.canonical_id == obj.pk:
            obj.canonical = None
        super().save_model(request, obj, form, change)
        if into:
            tag_groups.merge(obj, into)


@admin.register(TagMergeSuggestion)
class TagMergeSuggestionAdmin(admin.ModelAdmin):
    list_display = ["tag", "into", "similarity", "status", "created_at"]
    list_filter = ["status"]
    search_fields = ["tag__slug", "into__slug"]
    readonly_fields = ["tag", "into", "similarity", "status", "created_at", "decided_at"]
    actions = ["merge_selected", "dismiss_selected"]

    def has_add_permission(self, request):
        return False

    @admin.action(description="Merge: treat these tags as the same")
    def merge_selected(self, request, queryset):
        pending = queryset.filter(status=TagMergeSuggestion.Status.PENDING).select_related(
            "tag", "into"
        )
        for suggestion in pending:
            tag_groups.merge(suggestion.tag, suggestion.into)
        self.message_user(request, f"Merged {len(pending)} tag pair(s).")

    @admin.action(description="Dismiss: these tags mean different things")
    def dismiss_selected(self, request, queryset):
        count = queryset.filter(status=TagMergeSuggestion.Status.PENDING).update(
            status=TagMergeSuggestion.Status.DISMISSED, decided_at=timezone.now()
        )
        self.message_user(request, f"Dismissed {count} suggestion(s).")
