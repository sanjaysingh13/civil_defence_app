"""Django admin registration for BandobustDuty and assignments."""

from django.contrib import admin

from .models import BandobustAssignment
from .models import BandobustDuty


class BandobustAssignmentInline(admin.TabularInline):
    model = BandobustAssignment
    extra = 0
    autocomplete_fields = ("volunteer", "assigned_by")
    readonly_fields = ("assigned_at", "created_at", "updated_at")


@admin.register(BandobustDuty)
class BandobustDutyAdmin(admin.ModelAdmin):
    list_display = (
        "bandobust_number",
        "title",
        "unit",
        "start_date",
        "end_date",
        "is_locked",
        "created_by",
    )
    list_filter = ("is_locked", "unit", "start_date")
    search_fields = ("bandobust_number", "title", "location_text")
    autocomplete_fields = ("unit", "created_by")
    readonly_fields = ("bandobust_number", "created_at", "updated_at")
    inlines = [BandobustAssignmentInline]


@admin.register(BandobustAssignment)
class BandobustAssignmentAdmin(admin.ModelAdmin):
    list_display = ("bandobust", "volunteer", "assigned_by", "assigned_at")
    list_filter = ("bandobust__unit",)
    search_fields = (
        "volunteer__name",
        "bandobust__title",
        "bandobust__bandobust_number",
    )
    autocomplete_fields = ("bandobust", "volunteer", "assigned_by")
    readonly_fields = ("assigned_at", "created_at", "updated_at")
