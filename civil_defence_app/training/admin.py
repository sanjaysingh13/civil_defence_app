"""Training app — Django Admin configuration."""

from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin

from .models import AwarenessProgramme
from .models import AwarenessProgrammePhoto
from .models import Training
from .models import TrainingAttendance
from .models import TrainingInstance
from .models import TrainingInstancePhoto
from .models import TrainingSoiAttendance
from .models import TrainingSyllabusItem

# Tabular inlines emit ~5 POST fields per row; keep the inline table small so the
# change form stays fast and well under DATA_UPLOAD_MAX_NUMBER_FIELDS.
ATTENDANCE_INLINE_MAX = 150


# ─────────────────────────────────────────────────────────────────────────────
# INLINE: TrainingInstance nested inside Training detail page
# ─────────────────────────────────────────────────────────────────────────────

class TrainingInstanceInline(admin.TabularInline):
    """
    TabularInline displays related objects as rows inside the parent form.
    Here, TrainingInstances (batches) are shown directly on the Training page.
    """
    model          = TrainingInstance
    extra          = 0        # don't show empty extra rows by default
    fields         = ("unit", "batch_no", "location", "start_date", "end_date", "instructor")
    autocomplete_fields = ("unit",)


class TrainingSyllabusItemInline(admin.TabularInline):
    """Syllabus rows nested on the Training programme admin change page."""
    model  = TrainingSyllabusItem
    extra  = 1
    fields = ("sl_no", "subject", "period_type", "number_of_periods", "sort_order")
    ordering = ("sort_order", "pk")


# ─────────────────────────────────────────────────────────────────────────────
# INLINE: TrainingAttendance nested inside TrainingInstance detail page
# ─────────────────────────────────────────────────────────────────────────────

class TrainingAttendanceInline(admin.TabularInline):
    """Attendee list shown on each TrainingInstance page (small batches only)."""
    model  = TrainingAttendance
    extra  = 0
    fields = ("volunteer", "notes")
    autocomplete_fields = ("volunteer",)


class TrainingSoiAttendanceInline(admin.TabularInline):
    """SOI attendees nested on each TrainingInstance admin page."""
    model = TrainingSoiAttendance
    extra = 0
    fields = ("soi", "notes")
    autocomplete_fields = ("soi",)


class TrainingInstancePhotoInline(admin.TabularInline):
    """Photograph thumbnails / captions nested on the batch admin page."""
    model  = TrainingInstancePhoto
    extra  = 0
    fields = ("image", "caption", "sort_order", "uploaded_by")
    readonly_fields = ("uploaded_by",)
    ordering = ("sort_order", "pk")


@admin.register(Training)
class TrainingAdmin(admin.ModelAdmin):
    """
    Catalogue Training programmes (generic definitions + syllabus).

    Mutating programmes is application-Admin / superuser only — same rule as
    the website create/edit views. Other staff may still *view* rows so
    TrainingInstance autocomplete keeps working when editing batches.
    """

    list_display   = ("name", "training_type", "instance_count")
    list_filter    = ("training_type",)
    search_fields  = ("name",)
    # Website is the primary editor; admin still allows syllabus maintenance.
    inlines        = [TrainingSyllabusItemInline, TrainingInstanceInline]
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        (None, {
            "fields": ("name", "training_type", "description"),
        }),
        (_("Programme details"), {
            "fields": ("objective", "eligibility", "duration"),
        }),
        (_("Timestamps"), {
            "fields": ("created_at", "updated_at"),
            "classes": ("collapse",),
        }),
    )

    def instance_count(self, obj: Training) -> int:
        return obj.instances.count()
    instance_count.short_description = "Batches"  # type: ignore[attr-defined]

    def has_add_permission(self, request):
        # Only HQ Admin / superuser may create catalogue programmes.
        return is_volunteer_selection_admin(request.user)

    def has_change_permission(self, request, obj=None):
        # Same gate as TrainingProgrammeUpdateView on the website.
        return is_volunteer_selection_admin(request.user)

    def has_delete_permission(self, request, obj=None):
        return is_volunteer_selection_admin(request.user)

    def has_view_permission(self, request, obj=None):
        # Allow active staff to view (read-only) for FK autocomplete when
        # managing batches; mutation methods above still require Admin role.
        user = request.user
        if is_volunteer_selection_admin(user):
            return True
        return bool(getattr(user, "is_active", False) and getattr(user, "is_staff", False))


@admin.register(TrainingInstance)
class TrainingInstanceAdmin(admin.ModelAdmin):
    list_display   = ("training", "unit", "location", "start_date", "end_date", "instructor")
    list_filter    = ("training", "unit")
    search_fields  = ("location", "batch_no", "instructor")
    autocomplete_fields = ("training", "unit")
    readonly_fields = ("created_at", "updated_at", "attendance_admin_links")
    # Photos stay available even when the attendance inline is suppressed.
    inlines        = [
        TrainingInstancePhotoInline,
        TrainingAttendanceInline,
        TrainingSoiAttendanceInline,
    ]

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if obj and obj.pk and self._attendance_count(obj) >= ATTENDANCE_INLINE_MAX:
            if "attendance_admin_links" not in readonly:
                readonly.append("attendance_admin_links")
        else:
            readonly = [f for f in readonly if f != "attendance_admin_links"]
        return readonly

    def get_inline_instances(self, request, obj=None):
        # Hide only the attendance inline for huge batches; keep photographs.
        inlines = super().get_inline_instances(request, obj)
        if obj and obj.pk and self._attendance_count(obj) >= ATTENDANCE_INLINE_MAX:
            inlines = [
                inline
                for inline in inlines
                if not isinstance(inline, TrainingAttendanceInline)
            ]
        return inlines

    def attendance_admin_links(self, obj: TrainingInstance) -> str:
        count = self._attendance_count(obj)
        list_url = (
            reverse("admin:training_trainingattendance_changelist")
            + f"?training_instance__id__exact={obj.pk}"
        )
        add_url = (
            reverse("admin:training_trainingattendance_add")
            + f"?training_instance={obj.pk}"
        )
        return format_html(
            '<a href="{}">View {} attendee{}</a> &middot; '
            '<a href="{}">Add attendee</a>',
            list_url,
            count,
            "" if count == 1 else "s",
            add_url,
        )
    attendance_admin_links.short_description = "Attendees"  # type: ignore[attr-defined]

    @staticmethod
    def _attendance_count(obj: TrainingInstance) -> int:
        return obj.attendances.count()


@admin.register(TrainingAttendance)
class TrainingAttendanceAdmin(admin.ModelAdmin):
    list_display    = ("volunteer", "training_instance")
    list_filter     = ("training_instance__training", "training_instance")
    search_fields   = ("volunteer__name",)
    autocomplete_fields = ("volunteer", "training_instance")
    readonly_fields = ("created_at", "updated_at")

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        training_instance_id = request.GET.get("training_instance")
        if training_instance_id:
            initial["training_instance"] = training_instance_id
        return initial


@admin.register(TrainingSoiAttendance)
class TrainingSoiAttendanceAdmin(admin.ModelAdmin):
    list_display = ("soi", "training_instance")
    list_filter = ("training_instance__training", "training_instance")
    search_fields = ("soi__name",)
    autocomplete_fields = ("soi", "training_instance")
    readonly_fields = ("created_at", "updated_at")


@admin.register(TrainingInstancePhoto)
class TrainingInstancePhotoAdmin(admin.ModelAdmin):
    list_display = ("training_instance", "caption", "sort_order", "uploaded_by", "created_at")
    list_filter = ("training_instance__training",)
    search_fields = ("caption", "training_instance__location", "training_instance__batch_no")
    autocomplete_fields = ("training_instance", "uploaded_by")
    readonly_fields = ("created_at", "updated_at")


# ─────────────────────────────────────────────────────────────────────────────
# AWARENESS PROGRAMME (admin-only stub — TODO website CRUD)
# ─────────────────────────────────────────────────────────────────────────────


class AwarenessProgrammePhotoInline(admin.TabularInline):
    model = AwarenessProgrammePhoto
    extra = 0
    fields = ("image", "caption", "sort_order", "uploaded_by")
    readonly_fields = ("uploaded_by",)
    ordering = ("sort_order", "pk")


@admin.register(AwarenessProgramme)
class AwarenessProgrammeAdmin(admin.ModelAdmin):
    """
    Admin CRUD for Awareness Programmes until the website UI is built.

    TODO: Replace day-to-day use with a public list/detail/create workflow.
    """

    list_display = (
        "unit",
        "event_date",
        "number_of_participants",
        "venue",
        "created_at",
    )
    list_filter = ("unit", "event_date")
    search_fields = ("theme", "venue", "unit__name")
    autocomplete_fields = ("unit",)
    filter_horizontal = ("sois_conducting",)
    readonly_fields = ("created_at", "updated_at")
    inlines = [AwarenessProgrammePhotoInline]
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "unit",
                    "event_date",
                    "venue",
                    "theme",
                    "number_of_participants",
                    "sois_conducting",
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


@admin.register(AwarenessProgrammePhoto)
class AwarenessProgrammePhotoAdmin(admin.ModelAdmin):
    list_display = (
        "awareness_programme",
        "caption",
        "sort_order",
        "uploaded_by",
        "created_at",
    )
    search_fields = ("caption", "awareness_programme__theme")
    autocomplete_fields = ("awareness_programme", "uploaded_by")
    readonly_fields = ("created_at", "updated_at")
