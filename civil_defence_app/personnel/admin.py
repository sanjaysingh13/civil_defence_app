"""
Personnel app — Django Admin configuration.

Django's admin site is an auto-generated UI that lets authorised staff
browse, search, filter, create, edit and delete database records.

We customise it here by:
  - list_display  : columns shown in the list/table view
  - list_filter   : sidebar filter checkboxes
  - search_fields : powers the search bar (uses icontains under the hood)
  - readonly_fields : fields shown but not editable in the detail form
  - raw_id_fields / autocomplete_fields : for FK fields that could have
    thousands of choices (avoids a slow giant <select> dropdown)

Register a model with admin.site.register(Model, AdminClass) or the
@admin.register(Model) decorator.
"""

from django.contrib import admin
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import path
from django.urls import reverse

from .forms import UnitHierarchyForm
from .models import OfficeDutyMonthSubmission
from .models import Soi
from .models import Unit
from .models import Volunteer
from .models import VolunteerOfficeDutyMonth

# ─────────────────────────────────────────────────────────────────────────────
# UNIT ADMIN
# ─────────────────────────────────────────────────────────────────────────────


@admin.register(Unit)
class UnitAdmin(admin.ModelAdmin):
    """Admin config for the Unit (district) model."""

    # Columns shown in the changelist table.
    list_display = ("name", "slug", "parent", "volunteer_count", "created_at")

    # Sidebar filters — parent lets operators find HQ children quickly.
    list_filter = ("parent",)

    # Fields the search bar queries.  The ^ prefix means startswith,
    # = means exact, @ means full-text, no prefix means icontains.
    search_fields = ("name", "slug", "parent__name")

    # auto-populate slug from name when creating
    prepopulated_fields = {"slug": ("name",)}

    # Live-search widget for parent so the dropdown does not list every unit.
    autocomplete_fields = ("parent",)

    # Read-only timestamps
    readonly_fields = ("created_at", "updated_at")

    # Use a custom changelist template so we can show a "Manage hierarchy"
    # button above the unit table without hacking the default admin chrome.
    change_list_template = "admin/personnel/unit/change_list.html"

    @admin.display(
        description="Active Volunteers",
    )
    def volunteer_count(self, obj: Unit) -> int:
        """Custom column: count of active volunteers in this unit."""
        return obj.volunteers.filter(is_active=True).count()

    def get_urls(self):
        """
        Register the hierarchy manager next to the usual Unit CRUD URLs.

        ``admin_view`` wraps the callable with staff login + permission checks
        that Django admin already applies to ModelAdmin methods.
        """
        # Custom paths must come *before* ``super().get_urls()`` so they are
        # matched before the generic ``<object_id>/`` pattern.
        custom = [
            path(
                "manage-hierarchy/",
                self.admin_site.admin_view(self.manage_hierarchy_view),
                name="personnel_unit_manage_hierarchy",
            ),
        ]
        return custom + super().get_urls()

    def manage_hierarchy_view(self, request):
        """
        Admin page: two listboxes to set or clear a parent→child link.

        GET  → blank form + table of existing relationships.
        POST → validate, apply ``set`` or ``remove``, then redirect (PRG).
        """
        # Only staff who may change Units should rewrite the tree. Django's
        # admin_view already requires staff login; this adds the model perm.
        if not self.has_change_permission(request):
            # Redirect to the changelist rather than raising 403 so the user
            # still lands somewhere familiar inside Unit admin.
            messages.error(request, "You do not have permission to change units.")
            return redirect("admin:personnel_unit_changelist")

        # Existing links shown under the form so operators can see what is
        # already wired (e.g. CSA/NSA/SSA under Kolkata, HQ).
        existing_links = (
            Unit.objects.filter(parent__isnull=False)
            .select_related("parent")
            .order_by("parent__name", "name")
        )

        if request.method == "POST":
            form = UnitHierarchyForm(request.POST)
            # The two submit buttons both use name="action"; only the clicked
            # one is included in POST (set | remove).
            action = request.POST.get("action")
            if action not in {"set", "remove"}:
                messages.error(request, "Choose Set parent or Remove parent.")
            elif form.is_valid():
                parent = form.cleaned_data["parent"]
                child = form.cleaned_data["child"]

                if action == "set":
                    # Assign then full_clean so Unit.clean() can reject cycles
                    # (e.g. making HQ a child of CSA when CSA already under HQ).
                    child.parent = parent
                    try:
                        child.full_clean()
                    except ValidationError as exc:
                        # Prefer field-keyed messages ("parent: …") when present.
                        if hasattr(exc, "error_dict"):
                            for field, error_list in exc.error_dict.items():
                                for err in error_list:
                                    label = field if field != "__all__" else "Error"
                                    messages.error(request, f"{label}: {err.message}")
                        else:
                            for err in exc.messages:
                                messages.error(request, err)
                    else:
                        child.save()
                        messages.success(
                            request,
                            f"Set parent of “{child.name}” to “{parent.name}”.",
                        )
                        return redirect("admin:personnel_unit_manage_hierarchy")

                elif action == "remove":
                    # Only clear when the selected pair matches the stored
                    # relationship — avoids silently wiping a different parent.
                    if child.parent_id is None:
                        messages.warning(
                            request,
                            f"“{child.name}” has no parent to remove.",
                        )
                    elif child.parent_id != parent.pk:
                        messages.error(
                            request,
                            (
                                f"“{child.name}” is currently under "
                                f"“{child.parent.name}”, not “{parent.name}”. "
                                "Select the correct parent to remove the link."
                            ),
                        )
                    else:
                        child.parent = None
                        child.save()
                        messages.success(
                            request,
                            f"Removed parent link: “{child.name}” is no longer "
                            f"under “{parent.name}”.",
                        )
                        return redirect("admin:personnel_unit_manage_hierarchy")
            # Invalid form or failed set/remove: fall through to re-render.
        else:
            form = UnitHierarchyForm()

        # ``admin/base_site.html`` expects these context keys for chrome
        # (breadcrumbs, title, sidebar). ``opts`` drives the app/model labels.
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Manage unit hierarchy",
            "form": form,
            "existing_links": existing_links,
            "changelist_url": reverse("admin:personnel_unit_changelist"),
        }
        return render(
            request,
            "admin/personnel/unit/manage_hierarchy.html",
            context,
        )


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER ADMIN
# ─────────────────────────────────────────────────────────────────────────────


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

    # autocomplete_fields uses the search_fields defined in UnitAdmin to provide
    # a live-search widget instead of a huge dropdown.
    autocomplete_fields = ("unit",)

    # Organise the detail form into logical sections using fieldsets.
    # Each tuple is (section_title, {fields: [...]}).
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
                "classes": ("collapse",),  # collapsed by default (less clutter)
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


# ─────────────────────────────────────────────────────────────────────────────
# SOI ADMIN
# ─────────────────────────────────────────────────────────────────────────────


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


# ─────────────────────────────────────────────────────────────────────────────
# OFFICE DUTY ADMIN
# ─────────────────────────────────────────────────────────────────────────────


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
