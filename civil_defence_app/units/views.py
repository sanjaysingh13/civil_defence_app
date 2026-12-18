"""
Units app views — list and dashboard detail for Civil Defence units.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count
from django.db.models import Q
from django.views.generic import DetailView
from django.views.generic import ListView

from civil_defence_app.units.dashboard import build_unit_dashboard
from civil_defence_app.units.models import Unit


class UnitListView(LoginRequiredMixin, ListView):
    """
    Displays all Civil Defence units as a sortable table.

    Annotates each unit with its active volunteer count so we can show it
    in the table without an extra query per row.
    """

    model = Unit
    template_name = "units/unit_list.html"
    context_object_name = "units"

    def get_queryset(self):
        # annotate() adds volunteer_count without an N+1 query per row.
        return Unit.objects.annotate(
            volunteer_count=Count("volunteers", filter=Q(volunteers__is_active=True)),
        ).order_by("name")


class UnitDetailView(LoginRequiredMixin, DetailView):
    """
    Cross-domain dashboard for a single Unit.

    Unlike the volunteer roster at ``/personnel/volunteers/?unit=<pk>``, this
    page summarises personnel, incidents, equipment, trainings, vehicles, and
    bandobust activity — with Chart.js series passed as JSON via json_script.
    """

    model = Unit
    template_name = "units/unit_detail.html"
    context_object_name = "unit"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Build all aggregation sections in one helper (testable without HTTP).
        dashboard = build_unit_dashboard(self.object)
        context["dashboard"] = dashboard

        # Pass plain dicts so Django's json_script filter can serialise them
        # safely into <script type="application/json"> tags for Chart.js.
        context["incidents_chart"] = {
            "labels": dashboard["incidents"]["labels_display"],
            "counts": dashboard["incidents"]["incident_counts"],
            "deployed": dashboard["incidents"]["personnel_deployed"],
        }
        context["trainings_chart"] = {
            "labels": dashboard["trainings"]["labels_display"],
            "counts": dashboard["trainings"]["instance_counts"],
            "trainees": dashboard["trainings"]["trainee_counts"],
        }
        context["equipment_chart"] = {
            "labels": dashboard["equipment"]["labels"],
            "counts": dashboard["equipment"]["counts"],
        }
        context["vehicles_chart"] = {
            "type_labels": dashboard["vehicles"]["type_labels"],
            "type_counts": dashboard["vehicles"]["type_counts"],
            "status_labels": dashboard["vehicles"]["status_labels"],
            "status_counts": dashboard["vehicles"]["status_counts"],
        }
        context["bandobust_chart"] = {
            "labels": dashboard["bandobust"]["labels_display"],
            "counts": dashboard["bandobust"]["duty_counts"],
            "deployed": dashboard["bandobust"]["personnel_deployed"],
        }
        return context
