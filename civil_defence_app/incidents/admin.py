"""Incidents app — Django Admin configuration."""

from django.contrib import admin

from civil_defence_app.users.models import UserRole

from .models import Incident
from .models import IncidentAssignment
from .models import IncidentAssignmentPeriod
from .models import IncidentLog
from .models import IncidentMedia
from .models import IncidentSoiAssignment
from .models import Showcase
from .models import ShowcaseSpecialMention


class IncidentLogInline(admin.TabularInline):
    model  = IncidentLog
    extra  = 0
    fields = ("timestamp", "action_taken", "entered_by")
    readonly_fields = ("created_at",)


class IncidentAssignmentInline(admin.TabularInline):
    model  = IncidentAssignment
    extra  = 0
    fields = ("volunteer", "role", "deployment_basis", "notes")
    autocomplete_fields = ("volunteer",)


class IncidentSoiAssignmentInline(admin.TabularInline):
    model = IncidentSoiAssignment
    extra = 0
    fields = ("soi", "notes")
    autocomplete_fields = ("soi",)


class IncidentMediaInline(admin.TabularInline):
    model  = IncidentMedia
    extra  = 0
    fields = ("file", "caption", "tags")


class IncidentAssignmentPeriodInline(admin.TabularInline):
    model = IncidentAssignmentPeriod
    extra = 1
    fields = ("start_date", "end_date")


@admin.register(IncidentAssignment)
class IncidentAssignmentAdmin(admin.ModelAdmin):
    """
    Manage duty periods for one volunteer on one incident.

    Nested periods are not available inside the Incident change form, so this
    standalone admin is the place to edit stints in Django Admin.
    """

    list_display = (
        "volunteer",
        "incident",
        "role",
        "deployment_basis",
        "assigned_at",
    )
    list_filter = ("deployment_basis", "role")
    search_fields = ("volunteer__name", "incident__title", "incident__incident_number")
    autocomplete_fields = ("volunteer", "incident", "assigned_by")
    inlines = [IncidentAssignmentPeriodInline]


@admin.register(Incident)
class IncidentAdmin(admin.ModelAdmin):
    list_display   = ("incident_number", "title", "incident_type", "status", "unit", "start_time", "created_at")
    list_filter    = ("incident_type", "status", "unit")
    search_fields  = ("incident_number", "title", "location_text", "description")
    autocomplete_fields = ("unit",)
    # incident_number is auto-generated; mark as read-only so the admin
    # never shows an editable text box for it on the change form.
    readonly_fields = ("incident_number", "created_at", "updated_at")
    inlines        = [
        IncidentLogInline,
        IncidentAssignmentInline,
        IncidentSoiAssignmentInline,
        IncidentMediaInline,
    ]
    fieldsets = (
        ("Basic Info", {
            "fields": ("incident_number", "unit", "title", "incident_type", "status"),
        }),
        ("Location & Time", {
            "fields": ("location_text", "latitude", "longitude", "start_time", "end_time"),
        }),
        ("Details", {
            "fields": ("description", "final_report", "reported_by"),
        }),
        ("Timestamps", {
            "fields": ("created_at", "updated_at"),
            "classes": ("collapse",),
        }),
    )


# ─────────────────────────────────────────────────────────────────────────────
# SHOWCASE ADMIN
#
# Public visitors only *read* Showcases. Create / update / delete happens here.
# Permission helpers below require Django is_staff PLUS the app ADMIN role
# (or superuser), matching the plan — UIC staff accounts cannot manage these.
# ─────────────────────────────────────────────────────────────────────────────


def _user_may_manage_showcase(user) -> bool:
    """
    Return whether ``user`` may manage Showcase rows in Django admin.

    ``is_staff`` is required to reach admin at all; we additionally require the
    application ADMIN role (or Django superuser) so Unit In-Charge staff cannot
    publish public Showcases.
    """
    if not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return bool(
        getattr(user, "is_staff", False)
        and getattr(user, "role", None) == UserRole.ADMIN,
    )


class ShowcaseSpecialMentionInline(admin.TabularInline):
    """
    Inline rows for Volunteers / SOIs called out on a Showcase.

    ``autocomplete_fields`` uses VolunteerAdmin / SoiAdmin ``search_fields`` so
    editors type a name instead of scrolling a huge dropdown. Exactly one of
    volunteer or soi must be filled — Model.clean() enforces that on save.
    """

    model = ShowcaseSpecialMention
    extra = 1
    fields = ("volunteer", "soi", "rank", "commendation", "sort_order")
    autocomplete_fields = ("volunteer", "soi")
    ordering = ("sort_order", "pk")


@admin.register(Showcase)
class ShowcaseAdmin(admin.ModelAdmin):
    """
    Admin for curated public Incident Showcases.

    Media is intentionally not inlined: the public page always shows every
    ``IncidentMedia`` file on the selected Incident (see model help_text).
    """

    list_display = (
        "title",
        "incident",
        "is_published",
        "published_at",
        "created_at",
    )
    list_filter = ("is_published",)
    search_fields = ("title", "description", "incident__title", "incident__incident_number")
    # IncidentAdmin.search_fields powers the autocomplete popup for titles.
    autocomplete_fields = ("incident",)
    readonly_fields = ("created_at", "updated_at", "incident_media_hint")
    inlines = [ShowcaseSpecialMentionInline]
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "incident",
                    "incident_media_hint",
                    "title",
                    "description",
                    "is_published",
                    "published_at",
                ),
                "description": (
                    "The public Showcase page automatically displays all media "
                    "files attached to the selected Incident. Upload or manage "
                    "photos/videos on the Incident change page."
                ),
            },
        ),
        (
            "Timestamps",
            {
                "fields": ("created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )

    @admin.display(description="Incident media")
    def incident_media_hint(self, obj: Showcase) -> str:
        """
        Read-only count of media on the linked Incident.

        Reminds editors that Showcase does not store its own files — it reuses
        whatever is already attached to the Incident.
        """
        if not obj or not obj.incident_id:
            return "Select an Incident to see its media count."
        count = obj.incident.media_files.count()
        return f"{count} file(s) on this Incident (shown automatically on the public page)."

    def save_model(self, request, obj, form, change):
        """
        Persist the Showcase, filling blank title from the Incident.

        Model.save() already copies Incident.title when title is blank; calling
        super().save_model keeps admin's change-tracking hooks intact.
        """
        super().save_model(request, obj, form, change)

    # ── Permission gates (Admin role only) ───────────────────────────────────

    def has_module_permission(self, request):
        """Hide the Showcase section unless the user may manage Showcases."""
        return _user_may_manage_showcase(request.user)

    def has_view_permission(self, request, obj=None):
        return _user_may_manage_showcase(request.user)

    def has_add_permission(self, request):
        return _user_may_manage_showcase(request.user)

    def has_change_permission(self, request, obj=None):
        return _user_may_manage_showcase(request.user)

    def has_delete_permission(self, request, obj=None):
        return _user_may_manage_showcase(request.user)
