"""
Personnel app — Django Admin configuration.

Volunteer, SOI, and office-duty models are registered here.
Unit admin lives in ``civil_defence_app.units.admin``.
"""

from django.contrib import admin

from .models import OfficeDutyMonthSubmission
from .models import Soi
from .models import Volunteer
from .models import VolunteerOfficeDutyMonth


@admin.register(Volunteer)
class VolunteerAdmin(admin.ModelAdmin):
    """Admin config for the Volunteer model."""

    list_display = (
        "name",
        "serial_no",
        "unit",
        "block",
        "gender",
        "category",
        "blood_group",
        "mobile",
        "registration_date",
        "is_active",
    )

    list_filter = (
        "unit",
        "gender",
        "category",
        "blood_group",
        "is_active",
        "swasthya_sathi",
    )

    search_fields = ("name", "aadhar_no", "hrms_id", "mobile", "email", "serial_no")

    readonly_fields = ("created_at", "updated_at")

    # autocomplete_fields uses UnitAdmin.search_fields for a live-search widget.
    autocomplete_fields = ("unit",)

    fieldsets = (
        (
            "Organisational",
            {
                "fields": (
                    "unit",
                    "serial_no",
                    "block",
                    "is_active",
                    "derostered_on",
                    "deroster_reason",
                ),
            },
        ),
        (
            "Personal Information",
            {
                "fields": (
                    "name",
                    "gender",
                    "category",
                    "blood_group",
                    "dob",
                    "date_60",
                    "avatar",
                ),
            },
        ),
        (
            "Contact",
            {
                "fields": ("mobile", "email", "guardian_address"),
            },
        ),
        (
            "Government IDs & Schemes",
            {
                "fields": ("aadhar_no", "hrms_id", "swasthya_sathi"),
            },
        ),
        (
            "Education & Skills",
            {
                "fields": ("qualification", "computer_knowledge"),
            },
        ),
        (
            "Bank Details",
            {
                "fields": ("bank_details",),
                "classes": ("collapse",),
            },
        ),
        (
            "CD Registration & Training",
            {
                "fields": (
                    "registration_date",
                    "basic_training_details",
                    "special_training_details",
                    "extra_activities",
                    "exceptional_performance",
                    "documents_ref",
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


@admin.register(Soi)
class SoiAdmin(admin.ModelAdmin):
    """
    Admin config for Staff-officer Cum Instructor (permanent staff).

    Autocomplete on unit and linked user keeps the change form usable when
    there are many Units / User accounts in the database.
    """

    list_display = (
        "name",
        "unit",
        "gender",
        "blood_group",
        "hrms_number",
        "is_active",
        "user",
    )
    list_filter = ("unit", "gender", "blood_group", "is_active")
    search_fields = ("name", "aadhar_no", "hrms_number")
    readonly_fields = ("created_at", "updated_at")
    autocomplete_fields = ("unit", "user")
    fieldsets = (
        (
            "Organisational",
            {
                "fields": ("unit", "is_active", "user"),
            },
        ),
        (
            "Personal Information",
            {
                "fields": (
                    "name",
                    "gender",
                    "dob",
                    "blood_group",
                    "address",
                    "avatar",
                ),
            },
        ),
        (
            "Government IDs",
            {
                "fields": ("aadhar_no", "hrms_number"),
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


@admin.register(VolunteerOfficeDutyMonth)
class VolunteerOfficeDutyMonthAdmin(admin.ModelAdmin):
    list_display = (
        "volunteer",
        "year",
        "month",
        "days_worked",
        "nature_of_duty",
        "recorded_by",
        "updated_at",
    )
    list_filter = ("year", "month", "nature_of_duty", "volunteer__unit")
    search_fields = ("volunteer__name", "volunteer__serial_no")
    autocomplete_fields = ("volunteer", "recorded_by")
    readonly_fields = ("created_at", "updated_at")


@admin.register(OfficeDutyMonthSubmission)
class OfficeDutyMonthSubmissionAdmin(admin.ModelAdmin):
    list_display = ("unit", "year", "month", "submitted_by", "updated_at")
    list_filter = ("year", "month")
    search_fields = ("unit__name",)
    autocomplete_fields = ("unit", "submitted_by")
    readonly_fields = ("created_at", "updated_at")
