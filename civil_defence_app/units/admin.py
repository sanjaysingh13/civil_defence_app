"""
Units app — Django Admin configuration for Unit and hierarchy management.
"""

from django.contrib import admin
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import path
from django.urls import reverse

from civil_defence_app.units.forms import UnitHierarchyForm
from civil_defence_app.units.models import Unit


@admin.register(Unit)
class UnitAdmin(admin.ModelAdmin):
    """Admin config for the Unit (district) model."""

    # Columns shown in the changelist table.
    list_display = ("name", "slug", "parent", "volunteer_count", "created_at")

    # Sidebar filters — parent lets operators find HQ children quickly.
    list_filter = ("parent",)

    # Fields the search bar queries.
    search_fields = ("name", "slug", "parent__name")

    # Auto-populate slug from name when creating.
    prepopulated_fields = {"slug": ("name",)}

    # Live-search widget for parent so the dropdown does not list every unit.
    autocomplete_fields = ("parent",)

    # Read-only timestamps.
    readonly_fields = ("created_at", "updated_at")

    # Custom changelist template adds a "Manage hierarchy" button.
    change_list_template = "admin/units/unit/change_list.html"

    @admin.display(description="Active Volunteers")
    def volunteer_count(self, obj: Unit) -> int:
        """Custom column: count of active volunteers in this unit."""
        return obj.volunteers.filter(is_active=True).count()

    def get_urls(self):
        """
        Register the hierarchy manager next to the usual Unit CRUD URLs.

        ``admin_view`` wraps the callable with staff login + permission checks.
        Custom paths must come *before* ``super().get_urls()`` so they are
        matched before the generic ``<object_id>/`` pattern.
        """
        custom = [
            path(
                "manage-hierarchy/",
                self.admin_site.admin_view(self.manage_hierarchy_view),
                name="units_unit_manage_hierarchy",
            ),
        ]
        return custom + super().get_urls()

    def manage_hierarchy_view(self, request):
        """
        Admin page: two listboxes to set or clear a parent→child link.

        GET  → blank form + table of existing relationships.
        POST → validate, apply ``set`` or ``remove``, then redirect (PRG).
        """
        if not self.has_change_permission(request):
            messages.error(request, "You do not have permission to change units.")
            return redirect("admin:units_unit_changelist")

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
                    # Assign then full_clean so Unit.clean() can reject cycles.
                    child.parent = parent
                    try:
                        child.full_clean()
                    except ValidationError as exc:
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
                        return redirect("admin:units_unit_manage_hierarchy")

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
                        return redirect("admin:units_unit_manage_hierarchy")
            # Invalid form or failed set/remove: fall through to re-render.
        else:
            form = UnitHierarchyForm()

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Manage unit hierarchy",
            "form": form,
            "existing_links": existing_links,
            "changelist_url": reverse("admin:units_unit_changelist"),
        }
        return render(
            request,
            "admin/units/unit/manage_hierarchy.html",
            context,
        )
