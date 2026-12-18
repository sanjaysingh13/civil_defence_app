"""
Incidents app views.

Four views cover the complete incident lifecycle:

  IncidentListView     — paginated, filterable table of all incidents
  IncidentDetailView   — full detail page for one incident (assignments, log, media)
  IncidentDispatchView — Unit In-Charge logs a new call and dispatches resources
  IncidentReportView   — Unit In-Charge files the post-incident detailed report
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import UserPassesTestMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch
from django.db.models import Q
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import reverse
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.generic import CreateView
from django.views.generic import DeleteView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import TemplateView
from django.views.generic import UpdateView
from django.views.generic import View

from civil_defence_app.equipment.models import IncidentEquipment
from civil_defence_app.fleet.models import IncidentVehicle
from civil_defence_app.personnel.volunteer_scope import assignment_volunteer_name_order
from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin
from civil_defence_app.personnel.volunteer_scope import volunteer_name_order

from .forms import IncidentAssignmentBasisForm
from .forms import IncidentAssignmentPeriodForm
from .forms import IncidentDispatchForm
from .forms import IncidentEditForm
from .forms import IncidentLogForm
from .forms import IncidentMediaUploadForm
from .forms import IncidentReportForm
from .models import DeploymentBasis
from .models import Incident
from .models import IncidentAssignment
from .models import IncidentAssignmentPeriod
from .models import IncidentLog
from .models import IncidentMedia
from .models import IncidentSoiAssignment
from .models import IncidentStatus
from .models import IncidentType
from .models import Showcase
from .models import ShowcaseSpecialMention
from .permissions import can_change_incident
from .permissions import can_change_incident_log
from .permissions import can_create_incident
from .permissions import can_create_incident_log
from .permissions import can_delete_incident
from .permissions import can_delete_incident_assignment
from .permissions import can_delete_incident_log
from .permissions import can_manage_incident_assignments
from .permissions import is_incident_admin


def _apply_dispatch_assignment_rows(incident, rows, assigned_by):
    """
    Create assignments + first periods, or append periods for redeploys.

    ``rows`` is ``cleaned_data["dispatch_assignments"]`` —
    list of ``DispatchAssignmentRow``.
    """
    for row in rows:
        if row.append_period_only:
            assignment = IncidentAssignment.objects.get(
                incident=incident,
                volunteer=row.volunteer,
            )
        else:
            assignment = IncidentAssignment.objects.create(
                incident=incident,
                volunteer=row.volunteer,
                role=row.role,
                deployment_basis=row.deployment_basis,
                assigned_by=assigned_by,
            )
        IncidentAssignmentPeriod.objects.create(
            assignment=assignment,
            start_date=row.start_date,
            end_date=row.end_date,
        )


# ─────────────────────────────────────────────────────────────────────────────
# PERMISSION MIXIN
# ─────────────────────────────────────────────────────────────────────────────


class IncidentCreateRequiredMixin(UserPassesTestMixin):
    """
    Restricts a view to users with the UNIT_IN_CHARGE role who also have a
    unit assigned.  Django superusers bypass this check.

    How UserPassesTestMixin works:
      - Before dispatching the request, Django calls test_func().
      - If it returns False and the user is NOT authenticated → redirect to login.
      - If it returns False and the user IS authenticated → HTTP 403 Forbidden.

    Why also check user.unit?
      A Unit In-Charge without an assigned unit cannot create incidents because
      the unit is required on the Incident model.  We fail-fast here with a
      clear error message instead of crashing inside form_valid().
    """

    def test_func(self) -> bool:
        user = self.request.user
        return is_incident_admin(user) or (
            getattr(user, "is_unit_in_charge", False) and user.unit_id is not None
        )

    def handle_no_permission(self):
        """
        Called when test_func() returns False.
        If the user is logged in but lacks permission, show a helpful message
        and redirect to the incident list instead of showing a blank 403 page.
        """
        if self.request.user.is_authenticated:
            messages.error(
                self.request,
                "You must be an Admin or a Unit In-Charge with an assigned unit "
                "to perform this action.",
            )
            return redirect("incidents:incident-list")
        # Not logged in → go to login page (standard behaviour)
        return super().handle_no_permission()


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT LIST VIEW
# ─────────────────────────────────────────────────────────────────────────────


class IncidentListView(LoginRequiredMixin, ListView):
    """
    Paginated, filterable table of all incidents.

    Supports four optional GET parameters for filtering:
      q      — case-insensitive search on title
      status — one of PENDING / OPEN / CLOSED
      type   — incident type code (FLOOD, FIRE, …)
      unit   — primary key of the Unit

    select_related("unit") pre-fetches the related Unit object in the same
    SQL query to avoid N+1 queries when displaying inc.unit.name in the table.
    """

    model = Incident
    template_name = "incidents/incident_list.html"
    context_object_name = "incidents"
    paginate_by = 50

    def get_queryset(self):
        qs = Incident.objects.select_related("unit")

        # Read filter values from the GET query string (safe — empty string if absent).
        self.q = self.request.GET.get("q", "").strip()
        self.status = self.request.GET.get("status", "").strip()
        self.inc_type = self.request.GET.get("type", "").strip()
        self.unit_id = self.request.GET.get("unit", "").strip()

        if self.q:
            qs = qs.filter(title__icontains=self.q)
        if self.status:
            qs = qs.filter(status=self.status)
        if self.inc_type:
            qs = qs.filter(incident_type=self.inc_type)
        if self.unit_id:
            qs = qs.filter(unit_id=self.unit_id)

        return qs.order_by("-start_time", "-created_at")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["q"] = self.q
        context["selected_status"] = self.status
        context["selected_type"] = self.inc_type
        context["selected_unit"] = self.unit_id
        context["status_choices"] = IncidentStatus.choices
        context["type_choices"] = IncidentType.choices
        from civil_defence_app.units.models import Unit

        context["units"] = Unit.objects.order_by("name")
        return context


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT DETAIL VIEW
# ─────────────────────────────────────────────────────────────────────────────


class IncidentDetailView(LoginRequiredMixin, DetailView):
    """
    Full detail page for a single incident.

    Prefetches all related objects so that displaying the incident card,
    assignments, equipment allocations, vehicle allocations, log entries,
    and media files in the template does not cause N+1 queries.

    prefetch_related fetches related objects in separate SQL queries and
    caches them, whereas select_related uses SQL JOINs.  We use both:
      select_related  → unit, reported_by  (forward ForeignKeys — JOINs)
      prefetch_related → assignments, equipment, vehicles, logs, media
                         (reverse FK sets — separate queries with IN clauses)
    """

    model = Incident
    template_name = "incidents/incident_detail.html"

    def get_queryset(self):
        # Prefetch assignments ordered by volunteer name so the deployed-personnel
        # table is alphabetical (IncidentAssignment Meta.ordering is by time).
        return Incident.objects.select_related("unit", "reported_by").prefetch_related(
            Prefetch(
                "assignments",
                queryset=IncidentAssignment.objects.select_related(
                    "volunteer",
                    "assigned_by",
                )
                .prefetch_related("periods")
                .order_by(*assignment_volunteer_name_order()),
            ),
            Prefetch(
                "soi_assignments",
                queryset=IncidentSoiAssignment.objects.select_related(
                    "soi",
                    "assigned_by",
                ).order_by(Lower("soi__name")),
            ),
            "equipment_allocations__equipment",
            "vehicle_allocations__vehicle",
            "log_entries__entered_by",
            "media_files",
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Pass a boolean so the template can conditionally show the
        # "File Report" button only when the logged-in user owns the incident.
        user = self.request.user
        incident = self.object
        context["can_report"] = can_change_incident(user, incident)
        context["can_edit"] = can_change_incident(user, incident)
        context["can_delete"] = can_delete_incident(user, incident)
        context["can_add_log"] = can_create_incident_log(user, incident)
        # Show per-row Delete when Admin / owning UIC / superuser — same rule
        # as can_delete_incident_assignment, without needing a sample row.
        context["can_delete_assignments"] = can_manage_incident_assignments(
            user,
            incident,
        )
        context["deployment_basis_choices"] = DeploymentBasis.choices
        context["editable_log_ids"] = [
            entry.pk
            for entry in incident.log_entries.all()
            if can_change_incident_log(user, entry)
        ]
        return context


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT DISPATCH VIEW
# ─────────────────────────────────────────────────────────────────────────────


class IncidentDispatchView(IncidentCreateRequiredMixin, LoginRequiredMixin, View):
    """
    Unit In-Charge logs a new incoming call and dispatches resources.

    GET  → render the blank dispatch form filtered to the user's unit
    POST → validate the form; if valid:
             1. Save the Incident (incident_number is auto-generated in model.save)
             2. Create IncidentAssignment rows for each (volunteer, role) pair
                from cleaned_data["dispatch_assignments"]
             3. Create IncidentEquipment rows for each selected equipment item
             4. Create IncidentVehicle rows for each selected vehicle
           On success redirect to the new incident's detail page.

    Why use View instead of CreateView?
      CreateView only manages the main ModelForm.  Here we need to save
      related objects (assignments, equipment, vehicles) in one atomic
      transaction, so it is cleaner to override post() directly.
    """

    template_name = "incidents/incident_dispatch.html"

    def _selected_unit(self, data=None):
        """
        Resolve the unit before constructing resource querysets.

        Unit In-Charge users are always pinned to their account's unit. Admins
        select a unit using the form; accepting either POST or GET lets the
        page reload after unit selection and show only that unit's resources.
        """
        if not is_incident_admin(self.request.user):
            return self.request.user.unit

        raw_unit_id = (
            data.get("unit")
            if data is not None
            else self.request.GET.get("unit")
        )
        if not raw_unit_id:
            return None

        from civil_defence_app.units.models import Unit

        return Unit.objects.filter(pk=raw_unit_id).first()

    def _get_form(self, data=None):
        """
        Helper that builds the form with the current user's unit injected.
        Called from both get() and post() to avoid repeating the kwarg.
        """
        # Admin / CCDTI UIC may pick resources statewide; other UICs stay on
        # their managed unit tree. Owning-unit picker remains Admin-only.
        return IncidentDispatchForm(
            data=data,
            unit=self._selected_unit(data),
            allow_unit_selection=is_incident_admin(self.request.user),
            statewide_resources=is_volunteer_selection_admin(self.request.user),
        )

    def get(self, request, *args, **kwargs):
        """Render the blank dispatch form."""
        from django.shortcuts import render

        return render(
            request,
            self.template_name,
            {
                "form": self._get_form(),
                "can_select_unit": is_incident_admin(request.user),
            },
        )

    def post(self, request, *args, **kwargs):
        """Validate and save the incident + all resource allocations."""
        from django.db import transaction
        from django.shortcuts import render

        form = self._get_form(data=request.POST)

        if not form.is_valid():
            # Return the form with validation errors highlighted.
            return render(
                request,
                self.template_name,
                {
                    "form": form,
                    "can_select_unit": is_incident_admin(request.user),
                },
            )

        # ── Wrap everything in a database transaction ─────────────────────────
        # transaction.atomic() means: execute all the DB writes below as a
        # single unit.  If ANY write fails, ALL writes are rolled back so the
        # database never ends up in a half-saved state.
        with transaction.atomic():
            # 1. Save the Incident itself (commit=False would skip the DB write
            #    so we use commit=True — the default — here).
            incident = form.save(commit=False)
            selected_unit = (
                form.cleaned_data["unit"]
                if is_incident_admin(request.user)
                else request.user.unit
            )
            if not can_create_incident(request.user, selected_unit):
                raise PermissionDenied
            incident.unit = selected_unit
            incident.reported_by = request.user
            incident.status = IncidentStatus.OPEN
            # The model's save() auto-generates incident_number.
            incident.save()

            # 2. Create IncidentAssignment + first duty period per dispatch row.
            _apply_dispatch_assignment_rows(
                incident,
                form.cleaned_data["dispatch_assignments"],
                request.user,
            )

            # 2b. Optional SOI command-level assignments (0+).
            for soi in form.cleaned_data.get("dispatch_soi_assignments", []):
                IncidentSoiAssignment.objects.create(
                    incident=incident,
                    soi=soi,
                    assigned_by=request.user,
                )

            # 3. Create IncidentEquipment rows (optional field — may be empty).
            for equipment in form.cleaned_data.get("equipment_items", []):
                IncidentEquipment.objects.create(
                    incident=incident,
                    equipment=equipment,
                )

            # 4. Create IncidentVehicle rows (optional field — may be empty).
            for vehicle in form.cleaned_data.get("vehicles", []):
                IncidentVehicle.objects.create(
                    incident=incident,
                    vehicle=vehicle,
                    dispatched_at=incident.start_time or timezone.now(),
                    authorised_by=request.user,
                )

        messages.success(
            request,
            f"Incident {incident.incident_number} logged and resources dispatched.",
        )
        return redirect(
            reverse("incidents:incident-detail", kwargs={"pk": incident.pk})
        )


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT EDIT VIEW
# ─────────────────────────────────────────────────────────────────────────────


class IncidentEditView(LoginRequiredMixin, View):
    """
    Unit In-Charge updates an incident and may dispatch extra resources.

    GET  → pre-filled edit form showing current incident data plus pick-lists
           for *additional* volunteers / equipment / vehicles
    POST → save changed incident fields; append new assignment / allocation rows

    Owning UIC and Admin may edit open or closed incidents for units they
    control; other roles receive PermissionDenied from ``_get_incident``.
    """

    template_name = "incidents/incident_dispatch.html"

    def _incident_queryset(self):
        # Same A–Z volunteer (and SOI) order as IncidentDetailView so edit
        # screens that list current assignees stay consistent with detail.
        return Incident.objects.select_related("unit").prefetch_related(
            Prefetch(
                "assignments",
                queryset=IncidentAssignment.objects.select_related(
                    "volunteer",
                )
                .prefetch_related("periods")
                .order_by(*assignment_volunteer_name_order()),
            ),
            Prefetch(
                "soi_assignments",
                queryset=IncidentSoiAssignment.objects.select_related(
                    "soi",
                ).order_by(Lower("soi__name")),
            ),
            "equipment_allocations__equipment",
            "vehicle_allocations__vehicle",
        )

    def _get_incident(self, pk: int) -> Incident:
        incident = get_object_or_404(self._incident_queryset(), pk=pk)
        if not can_change_incident(self.request.user, incident):
            raise PermissionDenied
        return incident

    def _get_form(self, incident: Incident, data=None):
        # Admin edit still allows adding responders from any unit statewide.
        return IncidentEditForm(
            data=data,
            instance=incident,
            incident=incident,
            unit=incident.unit,
            statewide_resources=is_volunteer_selection_admin(self.request.user),
        )

    def get(self, request, pk, *args, **kwargs):
        from django.shortcuts import render

        incident = self._get_incident(pk)
        return render(
            request,
            self.template_name,
            {
                "form": self._get_form(incident),
                "incident": incident,
                "is_edit": True,
            },
        )

    def post(self, request, pk, *args, **kwargs):
        from django.db import transaction
        from django.shortcuts import render

        incident = self._get_incident(pk)
        form = self._get_form(incident, data=request.POST)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {
                    "form": form,
                    "incident": incident,
                    "is_edit": True,
                },
            )

        with transaction.atomic():
            incident = form.save()

            _apply_dispatch_assignment_rows(
                incident,
                form.cleaned_data["dispatch_assignments"],
                request.user,
            )

            for soi in form.cleaned_data.get("dispatch_soi_assignments", []):
                IncidentSoiAssignment.objects.create(
                    incident=incident,
                    soi=soi,
                    assigned_by=request.user,
                )

            for equipment in form.cleaned_data.get("equipment_items", []):
                IncidentEquipment.objects.create(
                    incident=incident,
                    equipment=equipment,
                )

            for vehicle in form.cleaned_data.get("vehicles", []):
                IncidentVehicle.objects.create(
                    incident=incident,
                    vehicle=vehicle,
                    dispatched_at=timezone.now(),
                    authorised_by=request.user,
                )

        messages.success(
            request,
            f"Incident {incident.incident_number} updated.",
        )
        return redirect(
            reverse("incidents:incident-detail", kwargs={"pk": incident.pk}),
        )


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT REPORT VIEW
# ─────────────────────────────────────────────────────────────────────────────


class IncidentReportView(LoginRequiredMixin, UpdateView):
    """
    Unit In-Charge files the detailed post-incident report.

    GET  → render the report form pre-populated with the incident's current
           data plus an empty media upload form
    POST → handle two possible submissions on the same page:
             a) Submitting the main report form (action="save_report")
             b) Uploading media files (action="upload_media")

    Why UpdateView?
      The report is an update to an existing Incident (changing final_report,
      end_time, status).  UpdateView automatically fetches the object via pk
      and pre-populates the form with the current field values.
    """

    model = Incident
    form_class = IncidentReportForm
    template_name = "incidents/incident_report.html"

    def get_queryset(self):
        """Fetch all incidents; the object helper makes the authorization decision."""
        return Incident.objects.select_related("unit")

    def get_object(self, queryset=None):
        incident = super().get_object(queryset)
        if not can_change_incident(self.request.user, incident):
            raise PermissionDenied
        return incident

    def get_form_kwargs(self):
        """
        Override to tell the form to use the datetime-local format for the
        end_time widget when the form is submitted via POST.
        """
        kwargs = super().get_form_kwargs()
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Add the media upload form to the context so it can be rendered
        # below the main report form on the same template.
        context["media_form"] = IncidentMediaUploadForm()
        # Also pass existing media files so the user can see what's already attached.
        context["existing_media"] = self.object.media_files.all()
        return context

    def get_success_url(self):
        """After a successful report save, redirect to the incident's detail page."""
        return reverse("incidents:incident-detail", kwargs={"pk": self.object.pk})

    def post(self, request, *args, **kwargs):
        """
        Route POST requests based on the hidden 'action' field in the form:
          action="upload_media" → handle file upload(s)
          anything else         → handle report form save
        """
        self.object = self.get_object()
        action = request.POST.get("action", "save_report")

        if action == "upload_media":
            return self._handle_media_upload(request)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        """Save a valid report and return to the incident detail page."""
        incident = form.save()
        messages.success(
            self.request,
            f"Report for {incident.incident_number} saved successfully.",
        )
        return redirect(self.get_success_url())

    def _handle_media_upload(self, request):
        """
        Process the media upload sub-form.

        request.FILES.getlist("files") returns a list of InMemoryUploadedFile
        objects — one per file the user selected in the file picker.
        We create one IncidentMedia row for each file.
        """
        files = request.FILES.getlist("files")
        caption = request.POST.get("caption", "").strip()

        if not files:
            messages.warning(request, "No files were selected for upload.")
        else:
            for f in files:
                IncidentMedia.objects.create(
                    incident=self.object,
                    file=f,
                    caption=caption,
                    uploaded_by=request.user,
                )
            messages.success(request, f"{len(files)} file(s) attached to the incident.")

        return redirect(
            reverse("incidents:incident-report", kwargs={"pk": self.object.pk}),
        )


# Deletion uses Django's two-step DeleteView contract: GET renders a warning,
# while only a CSRF-protected POST performs the cascade. The permission helper
# runs for both requests, so hidden buttons can never substitute for security.
class IncidentDeleteView(LoginRequiredMixin, DeleteView):
    """Confirm and delete one authorized incident."""

    model = Incident
    template_name = "incidents/confirm_delete.html"
    success_url = reverse_lazy("incidents:incident-list")

    def get_object(self, queryset=None):
        incident = super().get_object(queryset)
        if not can_delete_incident(self.request.user, incident):
            raise PermissionDenied
        return incident

    def form_valid(self, form):
        messages.success(
            self.request,
            f"Incident {self.object.incident_number} deleted.",
        )
        return super().form_valid(form)


# Diary-entry CRUD is intentionally nested beneath its parent incident in the
# user journey. Create authorizes the parent; update/delete authorize the entry
# and inherit unit and closed-state rules from ``entry.incident``.
class IncidentLogCreateView(LoginRequiredMixin, CreateView):
    """Add one chronological diary entry to an incident."""

    model = IncidentLog
    form_class = IncidentLogForm
    template_name = "incidents/incident_log_form.html"

    def dispatch(self, request, *args, **kwargs):
        self.incident = get_object_or_404(Incident, pk=kwargs["incident_pk"])
        if not can_create_incident_log(request.user, self.incident):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        form.instance.incident = self.incident
        form.instance.entered_by = self.request.user
        messages.success(self.request, "Incident diary entry added.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["incident"] = self.incident
        context["is_edit"] = False
        return context

    def get_success_url(self):
        return reverse("incidents:incident-detail", kwargs={"pk": self.incident.pk})


class IncidentLogUpdateView(LoginRequiredMixin, UpdateView):
    """Edit one authorized incident diary entry."""

    model = IncidentLog
    form_class = IncidentLogForm
    template_name = "incidents/incident_log_form.html"
    context_object_name = "entry"

    def get_queryset(self):
        return IncidentLog.objects.select_related("incident")

    def get_object(self, queryset=None):
        entry = super().get_object(queryset)
        if not can_change_incident_log(self.request.user, entry):
            raise PermissionDenied
        return entry

    def form_valid(self, form):
        messages.success(self.request, "Incident diary entry updated.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["incident"] = self.object.incident
        context["is_edit"] = True
        return context

    def get_success_url(self):
        return reverse(
            "incidents:incident-detail",
            kwargs={"pk": self.object.incident_id},
        )


class IncidentLogDeleteView(LoginRequiredMixin, DeleteView):
    """Confirm and delete one authorized incident diary entry."""

    model = IncidentLog
    template_name = "incidents/confirm_delete.html"
    context_object_name = "entry"

    def get_queryset(self):
        return IncidentLog.objects.select_related("incident")

    def get_object(self, queryset=None):
        entry = super().get_object(queryset)
        if not can_delete_incident_log(self.request.user, entry):
            raise PermissionDenied
        return entry

    def form_valid(self, form):
        messages.success(self.request, "Incident diary entry deleted.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse(
            "incidents:incident-detail",
            kwargs={"pk": self.object.incident_id},
        )


# Assignment removal is POST-only (no confirmation page). The detail template
# posts a small CSRF-protected form per volunteer row; GET is rejected so a
# casual link click can never delete. Authorization is Django is_superuser only.
class IncidentAssignmentDeleteView(LoginRequiredMixin, View):
    """Remove one volunteer assignment from an incident (superuser, POST only)."""

    # Django class-based views consult this list before calling get/post/etc.
    # Restricting to "post" means a GET to this URL returns HTTP 405 Method Not
    # Allowed instead of accidentally exposing a delete path.
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        # select_related loads the volunteer name and incident pk in one query
        # so we can build the success message and redirect without extra hits.
        assignment = get_object_or_404(
            IncidentAssignment.objects.select_related("incident", "volunteer"),
            pk=kwargs["pk"],
        )
        # Re-check permission here even though the template only shows the
        # button to superusers — never trust UI visibility as security.
        if not can_delete_incident_assignment(request.user, assignment):
            raise PermissionDenied

        # Capture values before delete(); after delete the FK fields on the
        # in-memory object may still work, but reading them first is clearer.
        incident_pk = assignment.incident_id
        volunteer_name = assignment.volunteer.name
        assignment.delete()
        messages.success(
            request,
            f"Removed {volunteer_name} from the incident dispatch list.",
        )
        return redirect("incidents:incident-detail", pk=incident_pk)


class IncidentAssignmentPeriodUpdateView(LoginRequiredMixin, View):
    """POST: save start/end for one duty period (detail-page in-place edit)."""

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        period = get_object_or_404(
            IncidentAssignmentPeriod.objects.select_related(
                "assignment__incident",
                "assignment__volunteer",
            ),
            pk=kwargs["pk"],
        )
        assignment = period.assignment
        if not can_manage_incident_assignments(request.user, assignment.incident):
            raise PermissionDenied

        form = IncidentAssignmentPeriodForm(request.POST, instance=period)
        if form.is_valid():
            form.save()
            messages.success(
                request,
                f"Updated duty period for {assignment.volunteer.name}.",
            )
        else:
            messages.error(
                request,
                "Could not update duty period: "
                + "; ".join(e for errs in form.errors.values() for e in errs),
            )
        return redirect("incidents:incident-detail", pk=assignment.incident_id)


class IncidentAssignmentPeriodCreateView(LoginRequiredMixin, View):
    """POST: append a duty period to an existing volunteer assignment."""

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        assignment = get_object_or_404(
            IncidentAssignment.objects.select_related("incident", "volunteer"),
            pk=kwargs["pk"],
        )
        if not can_manage_incident_assignments(request.user, assignment.incident):
            raise PermissionDenied

        form = IncidentAssignmentPeriodForm(request.POST)
        if form.is_valid():
            period = form.save(commit=False)
            period.assignment = assignment
            period.save()
            messages.success(
                request,
                f"Added duty period for {assignment.volunteer.name}.",
            )
        else:
            messages.error(
                request,
                "Could not add duty period: "
                + "; ".join(e for errs in form.errors.values() for e in errs),
            )
        return redirect("incidents:incident-detail", pk=assignment.incident_id)


class IncidentAssignmentPeriodDeleteView(LoginRequiredMixin, View):
    """POST: delete one duty period (assignment remains if other periods exist)."""

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        period = get_object_or_404(
            IncidentAssignmentPeriod.objects.select_related(
                "assignment__incident",
                "assignment__volunteer",
            ),
            pk=kwargs["pk"],
        )
        assignment = period.assignment
        if not can_manage_incident_assignments(request.user, assignment.incident):
            raise PermissionDenied

        volunteer_name = assignment.volunteer.name
        incident_pk = assignment.incident_id
        period.delete()
        messages.success(
            request,
            f"Removed a duty period for {volunteer_name}.",
        )
        return redirect("incidents:incident-detail", pk=incident_pk)


class IncidentAssignmentBasisUpdateView(LoginRequiredMixin, View):
    """POST: update QRT vs extraordinary on an assignment."""

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        assignment = get_object_or_404(
            IncidentAssignment.objects.select_related("incident", "volunteer"),
            pk=kwargs["pk"],
        )
        if not can_manage_incident_assignments(request.user, assignment.incident):
            raise PermissionDenied

        form = IncidentAssignmentBasisForm(request.POST, instance=assignment)
        if form.is_valid():
            form.save()
            messages.success(
                request,
                f"Updated deployment basis for {assignment.volunteer.name}.",
            )
        else:
            messages.error(request, "Could not update deployment basis.")
        return redirect("incidents:incident-detail", pk=assignment.incident_id)


# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC SHOWCASE
#
# No LoginRequiredMixin — citizens may view without an account. CRUD lives in
# Django admin only. Ordering uses (published_at, pk) so "latest" and the
# older/newer arrows stay deterministic when two rows share a timestamp.
# ─────────────────────────────────────────────────────────────────────────────


def _showcase_queryset():
    """
    Build the base queryset for public Showcase pages.

    ``select_related`` / ``prefetch_related`` cut N+1 queries for the carousel
    (Incident media) and special-mention portraits (Volunteer / SOI avatars).
    Mentions are ordered by ``sort_order`` so the template can iterate as-is.
    """
    # Prefetch is a Django helper that runs a second query for related objects
    # and attaches them to each Showcase in memory — avoiding one SQL query
    # per Showcase when the template loops over special_mentions.
    mentions_qs = ShowcaseSpecialMention.objects.select_related(
        "volunteer",
        "soi",
    ).order_by("sort_order", "pk")
    return (
        Showcase.published_queryset()
        .select_related("incident")
        .prefetch_related(
            "incident__media_files",
            Prefetch("special_mentions", queryset=mentions_qs),
        )
    )


def _showcase_neighbors(showcase: Showcase):
    """
    Return ``(older, newer)`` published Showcases adjacent in time.

    "Older" means earlier ``published_at`` (or same time with smaller pk) —
    the arrow that steps *back* in the archive. "Newer" is the opposite
    direction toward the featured latest entry.
    """
    # Base set of published rows excluding the current Showcase itself.
    qs = Showcase.published_queryset().exclude(pk=showcase.pk)
    published_at = showcase.published_at

    # Older: published before this one, or same instant with a smaller pk.
    # Order descending so the first hit is the closest older neighbor.
    older = (
        qs.filter(
            Q(published_at__lt=published_at)
            | Q(published_at=published_at, pk__lt=showcase.pk),
        )
        .order_by("-published_at", "-pk")
        .first()
    )

    # Newer: published after this one, or same instant with a larger pk.
    # Order ascending so the first hit is the closest newer neighbor.
    newer = (
        qs.filter(
            Q(published_at__gt=published_at)
            | Q(published_at=published_at, pk__gt=showcase.pk),
        )
        .order_by("published_at", "pk")
        .first()
    )
    return older, newer


class ShowcaseLatestView(TemplateView):
    """
    Public entry point: show the newest published Showcase, or an empty state.

    Using TemplateView (instead of DetailView) lets us render a friendly empty
    page when no Showcase has been published yet, without raising Http404.
    """

    template_name = "incidents/showcase_detail.html"

    def get_context_data(self, **kwargs):
        """
        Attach the latest Showcase (if any) plus older/newer neighbor links.

        ``get_context_data`` is Django's hook for adding template variables on
        class-based views that inherit from ContextMixin / TemplateView.
        """
        context = super().get_context_data(**kwargs)
        # First() after Meta ordering (-published_at, -pk) is the featured one.
        showcase = _showcase_queryset().first()
        context["showcase"] = showcase
        context["is_latest"] = True
        if showcase is None:
            # Empty state: template shows a message; hide navigation arrows.
            context["older_showcase"] = None
            context["newer_showcase"] = None
            context["media_list"] = []
            context["mentions"] = []
            return context

        older, newer = _showcase_neighbors(showcase)
        context["older_showcase"] = older
        context["newer_showcase"] = newer
        # Prefetch means .all() hits the cache, not a new query per access.
        context["media_list"] = list(showcase.incident.media_files.all())
        context["mentions"] = list(showcase.special_mentions.all())
        return context


class ShowcaseDetailView(DetailView):
    """
    Public page for one published Showcase, addressed by primary key.

    Unpublished (or missing) rows raise Http404 via get_queryset() so citizens
    cannot peek at drafts by guessing URLs.
    """

    model = Showcase
    template_name = "incidents/showcase_detail.html"
    context_object_name = "showcase"

    def get_queryset(self):
        """Restrict DetailView lookup to published Showcases with media prefetch."""
        return _showcase_queryset()

    def get_context_data(self, **kwargs):
        """Add carousel media, mentions, and time-step neighbors for the arrows."""
        context = super().get_context_data(**kwargs)
        showcase = self.object
        older, newer = _showcase_neighbors(showcase)
        # Compare against the absolute latest so the template can label the page.
        latest = Showcase.published_queryset().values_list("pk", flat=True).first()
        context["is_latest"] = latest == showcase.pk
        context["older_showcase"] = older
        context["newer_showcase"] = newer
        context["media_list"] = list(showcase.incident.media_files.all())
        context["mentions"] = list(showcase.special_mentions.all())
        return context
