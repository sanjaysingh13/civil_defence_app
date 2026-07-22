"""Training app — Django Admin configuration."""

from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .models import Training
from .models import TrainingAttendance
from .models import TrainingInstance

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


# ─────────────────────────────────────────────────────────────────────────────
# INLINE: TrainingAttendance nested inside TrainingInstance detail page
# ─────────────────────────────────────────────────────────────────────────────

class TrainingAttendanceInline(admin.TabularInline):
    """Attendee list shown on each TrainingInstance page (small batches only)."""
    model  = TrainingAttendance
    extra  = 0
    fields = ("volunteer", "certificate_no", "notes")
    autocomplete_fields = ("volunteer",)


@admin.register(Training)
class TrainingAdmin(admin.ModelAdmin):
    list_display   = ("name", "training_type", "instance_count")
    list_filter    = ("training_type",)
    search_fields  = ("name",)
    inlines        = [TrainingInstanceInline]
    readonly_fields = ("created_at", "updated_at")

    def instance_count(self, obj: Training) -> int:
        return obj.instances.count()
    instance_count.short_description = "Batches"  # type: ignore[attr-defined]


@admin.register(TrainingInstance)
class TrainingInstanceAdmin(admin.ModelAdmin):
    list_display   = ("training", "unit", "location", "start_date", "end_date", "instructor")
    list_filter    = ("training", "unit")
    search_fields  = ("location", "batch_no", "instructor")
    autocomplete_fields = ("training", "unit")
    readonly_fields = ("created_at", "updated_at", "attendance_admin_links")
    inlines        = [TrainingAttendanceInline]

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if obj and obj.pk and self._attendance_count(obj) >= ATTENDANCE_INLINE_MAX:
            if "attendance_admin_links" not in readonly:
                readonly.append("attendance_admin_links")
        else:
            readonly = [f for f in readonly if f != "attendance_admin_links"]
        return readonly

    def get_inline_instances(self, request, obj=None):
        if obj and obj.pk and self._attendance_count(obj) >= ATTENDANCE_INLINE_MAX:
            return []
        return super().get_inline_instances(request, obj)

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
    list_display    = ("volunteer", "training_instance", "certificate_no")
    list_filter     = ("training_instance__training", "training_instance")
    search_fields   = ("volunteer__name", "certificate_no")
    autocomplete_fields = ("volunteer", "training_instance")
    readonly_fields = ("created_at", "updated_at")

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        training_instance_id = request.GET.get("training_instance")
        if training_instance_id:
            initial["training_instance"] = training_instance_id
        return initial
