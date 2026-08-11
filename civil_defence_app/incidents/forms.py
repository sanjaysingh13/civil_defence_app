"""
Incidents app forms.

Three forms handle the Unit In-Charge's incident workflow:

  1. IncidentDispatchForm
        The Unit In-Charge receives a call → fills this form to:
          a) create a new Incident record
          b) select volunteers to dispatch (required — at least one)
          c) select equipment from the unit's inventory (optional)
          d) select vehicles from the unit's fleet (optional)

        The volunteer / equipment / vehicle querysets are scoped to the
        owning unit and any descendant units (parent–child Unit tree), so
        an HQ Unit In-Charge can draw resources from child units.

  2. IncidentReportForm
        After operations conclude, the Unit In-Charge fills this to:
          a) write the full narrative report
          b) record the end time
          c) change status to CLOSED

  3. IncidentMediaUploadForm
        A standalone form rendered on the report page that lets the
        Unit In-Charge attach one or more photos / videos to the incident.
        Multiple files are collected from the HTTP request via
        request.FILES.getlist("files") in the view.
"""

from itertools import zip_longest

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

# ─────────────────────────────────────────────────────────────────────────────
# CUSTOM MULTI-FILE INPUT WIDGET
#
# Django 4.1+ raised a ValueError if you tried to set multiple=True on the
# built-in FileInput or ClearableFileInput widgets because they don't handle
# the resulting list of files internally.  We create a thin subclass that
# explicitly opts in to multi-file selection by setting the class attribute
# `allow_multiple_selected = True`.  The actual multi-file reading is then
# done in the view via  request.FILES.getlist("files").
# ─────────────────────────────────────────────────────────────────────────────


class MultipleFileInput(forms.FileInput):
    """FileInput subclass that allows selecting multiple files at once."""

    allow_multiple_selected = True


# Import the models from sibling apps using their full app paths.
# Django resolves these after all apps are loaded; this pattern avoids
# circular-import issues caused by importing at module level from another app.
from civil_defence_app.equipment.models import Equipment
from civil_defence_app.fleet.models import Vehicle
from civil_defence_app.personnel.models import Soi
from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.models import Volunteer
from civil_defence_app.personnel.volunteer_scope import volunteer_name_order

from .models import Incident
from .models import IncidentAssignmentRole
from .models import IncidentLog
from .models import IncidentStatus


def _multi_value_list(data, key: str) -> list:
    """
    Read a possibly repeated POST key as a list.

    ``request.POST`` is a QueryDict (has ``getlist``); unit tests often pass a
    plain dict with list values — this helper supports both.
    """
    if hasattr(data, "getlist"):
        return list(data.getlist(key))
    raw = data.get(key, [])
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return list(raw)
    return [raw]


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT DISPATCH FORM
# ─────────────────────────────────────────────────────────────────────────────


class IncidentDispatchForm(forms.ModelForm):
    """
    Form for logging a new incident call and dispatching resources.

    How it works:
      - Volunteer dispatch is *not* a ModelForm field: the template posts
        parallel lists ``assignment_volunteer`` (primary keys) and
        ``assignment_role`` (IncidentAssignmentRole values).  :meth:`clean`
        zips them into ``cleaned_data["dispatch_assignments"]`` as
        ``list[tuple[Volunteer, str]]``.

      - The extra fields ``equipment_items`` and ``vehicles`` are not on the
        Incident model; the view creates IncidentEquipment / IncidentVehicle
        rows after the Incident is saved.

      - ``__init__`` receives ``unit=`` from the view. ``statewide_resources``
        (Admin) opens volunteers, equipment, and vehicles statewide; UIC stays
        on the owning unit's managed tree. Volunteer autocomplete hits
        ``personnel:volunteer-search`` (AJAX).

    Widget choices:
      - Equipment and vehicles use SelectMultiple list-boxes (Ctrl/Cmd multi-select).
      - Standard Incident fields use Bootstrap 5 ``form-control`` / ``form-select``.
    """

    # Admins choose the target unit before selecting responders and resources.
    # Unit In-Charge users never receive this field; their assigned unit is
    # supplied and enforced by the view.
    unit = forms.ModelChoiceField(
        queryset=Unit.objects.order_by("name"),
        required=False,
        label=_("Owning Unit"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    # ── Equipment multi-select (OPTIONAL) ─────────────────────────────────────
    equipment_items = forms.ModelMultipleChoiceField(
        queryset=Equipment.objects.none(),
        required=False,
        label=_("Equipment to Deploy (optional)"),
        help_text=_(
            "Type to search. Admins may pick any unit statewide; "
            "Unit In-Charge sees their unit and subunits."
        ),
        widget=forms.SelectMultiple(
            attrs={
                # Options are added by AJAX autocomplete chips — never dump the
                # full statewide pool into the HTML page.
                "class": "d-none",
                "id": "id_equipment_items",
                "aria-hidden": "true",
            }
        ),
    )

    # ── Vehicle multi-select (OPTIONAL) ───────────────────────────────────────
    vehicles = forms.ModelMultipleChoiceField(
        queryset=Vehicle.objects.none(),
        required=False,
        label=_("Vehicles to Dispatch (optional)"),
        help_text=_(
            "Type to search. Admins may pick any unit statewide; "
            "Unit In-Charge sees their unit and subunits."
        ),
        widget=forms.SelectMultiple(
            attrs={
                "class": "d-none",
                "id": "id_vehicles",
                "aria-hidden": "true",
            }
        ),
    )

    class Meta:
        # Tell Django this ModelForm is backed by the Incident model.
        # Only the fields listed here are rendered in the HTML form;
        # the rest (unit, reported_by, incident_number, status) are set
        # programmatically inside the view's form_valid() method.
        model = Incident
        fields = [
            "title",
            "incident_type",
            "location_text",
            "start_time",
            "description",
        ]

        # widgets dict maps field names to custom widget instances.
        # Bootstrap's 'form-control' class gives consistent styling.
        # 'type': 'datetime-local' renders a native date+time picker in browsers.
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g. Flash flood in Alipurduar Block I",
                    "autofocus": True,
                }
            ),
            "incident_type": forms.Select(
                attrs={
                    "class": "form-select",
                }
            ),
            "location_text": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "Village, Block, PS, nearest landmark…",
                }
            ),
            "start_time": forms.DateTimeInput(
                attrs={"class": "form-control", "type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
            "description": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 3,
                    "placeholder": "Brief description of the situation as reported…",
                }
            ),
        }

    def __init__(
        self,
        *args,
        unit=None,
        allow_unit_selection: bool = False,
        statewide_resources: bool = False,
        # Legacy alias — same as statewide_resources (volunteers + gear + fleet).
        statewide_volunteers: bool | None = None,
        **kwargs,
    ):
        """
        Override __init__ to inject the owning unit and filter resource querysets.

        Parameters
        ----------
        unit : personnel.Unit | None
            Owning unit for the incident (UIC home unit, or Admin pick).
        statewide_resources : bool
            When True (Admin), volunteers, equipment, and vehicles are statewide.
            When False (UIC), all three follow the owning unit's managed tree.
        """
        # Call the parent __init__ first so self.fields is populated.
        super().__init__(*args, **kwargs)

        self._allow_unit_selection = allow_unit_selection
        # Prefer the new name; accept statewide_volunteers for older call sites.
        if statewide_volunteers is not None:
            statewide_resources = statewide_volunteers
        self._statewide_resources = statewide_resources
        # Keep alias used by volunteer helpers written against the old flag.
        self._statewide_volunteers = statewide_resources
        if allow_unit_selection:
            self.fields["unit"].required = True
            if unit is not None:
                self.initial["unit"] = unit
        else:
            self.fields.pop("unit")

        # Owning unit is required for the Incident.unit FK. Resource pick-lists
        # expand statewide for Admin; UIC uses this unit's managed tree.
        self._unit = unit
        # Cache the managed pk list once so UIC volunteer / equipment / vehicle
        # filters share the same tree walk.
        self._managed_unit_ids = unit.managed_unit_ids() if unit is not None else []

        from civil_defence_app.personnel.resource_scope import (
            available_vehicles_queryset,
        )
        from civil_defence_app.personnel.resource_scope import (
            functional_equipment_queryset,
        )

        # Admin: statewide OK/AVAILABLE pools. UIC: managed tree (empty if no unit).
        self.fields["equipment_items"].queryset = functional_equipment_queryset(
            statewide=self._statewide_resources,
            unit=unit,
        )
        self.fields["vehicles"].queryset = available_vehicles_queryset(
            statewide=self._statewide_resources,
            unit=unit,
        )

        # Pre-populate start_time with the current local time so the user
        # doesn't have to type it manually for an urgent dispatch.
        # The format must match the datetime-local HTML input: "YYYY-MM-DDTHH:MM"
        if not self.initial.get("start_time"):
            self.initial["start_time"] = timezone.now().strftime("%Y-%m-%dT%H:%M")

    @property
    def assignment_role_choices(self):
        """(value, label) tuples for IncidentAssignmentRole — template role <select>s."""
        return IncidentAssignmentRole.choices

    def _volunteer_pool_queryset(self):
        """
        Active volunteers allowed for this form (no edit-time exclusions).

        Admin (``statewide_resources``): every active volunteer.
        UIC: owning unit + descendants. Empty when UIC has no unit context.
        """
        if self._statewide_resources:
            return (
                Volunteer.objects.filter(is_active=True)
                .select_related("unit")
                .order_by(*volunteer_name_order())
            )
        if self._unit is None:
            return Volunteer.objects.none()
        return (
            Volunteer.objects.filter(
                unit_id__in=self._managed_unit_ids,
                is_active=True,
            )
            .select_related("unit")
            .order_by(*volunteer_name_order())
        )

    def _volunteer_label(self, vol: Volunteer) -> str:
        """Display label for chips / failed-POST rebuild (unit when multi-scope)."""
        from civil_defence_app.personnel.volunteer_scope import (
            volunteer_autocomplete_label,
        )

        # Statewide Admin or multi-unit UIC tree → show "Name (Unit)".
        show_unit = self._statewide_resources or len(self._managed_unit_ids) > 1
        return volunteer_autocomplete_label(vol, show_unit=show_unit)

    def volunteers_for_dispatch(self):
        """
        Active volunteers available for dispatch (empty-state checks / tests).

        Live autocomplete uses ``personnel:volunteer-search`` instead of
        embedding this list in the page (statewide Admin pools are too large).
        """
        return self._volunteer_pool_queryset()

    def _soi_pool_queryset(self):
        """
        Active SOIs allowed for this form (no edit-time exclusions).

        Same Admin statewide / UIC managed-tree rule as volunteers.
        """
        if self._statewide_resources:
            return (
                Soi.objects.filter(is_active=True)
                .select_related("unit")
                .order_by("unit__name", "name")
            )
        if self._unit is None:
            return Soi.objects.none()
        return (
            Soi.objects.filter(
                unit_id__in=self._managed_unit_ids,
                is_active=True,
            )
            .select_related("unit")
            .order_by("unit__name", "name")
        )

    def _soi_label(self, soi: Soi) -> str:
        """Display label for SOI chips / failed-POST rebuild."""
        from civil_defence_app.personnel.soi_scope import soi_autocomplete_label

        show_unit = self._statewide_resources or len(self._managed_unit_ids) > 1
        return soi_autocomplete_label(soi, show_unit=show_unit)

    def sois_for_dispatch(self):
        """Active SOIs available for dispatch (empty-state checks / tests)."""
        return self._soi_pool_queryset()

    def posted_soi_dispatch_rows(self) -> list[dict[str, str]]:
        """
        After a failed POST, rebuild SOI assignment rows so picks are not lost.

        Each dict: value=PK, label=display name. No role field (unlike volunteers).
        """
        if not self.is_bound:
            return []
        ids = _multi_value_list(self.data, "assignment_soi")
        rows: list[dict[str, str]] = []
        for pk_str in ids:
            if not pk_str:
                continue
            display_name = str(pk_str)
            try:
                pk_int = int(pk_str)
            except (TypeError, ValueError):
                rows.append({"value": str(pk_str), "label": display_name})
                continue
            soi = Soi.objects.filter(pk=pk_int).select_related("unit").first()
            if soi is not None:
                display_name = self._soi_label(soi)
            rows.append({"value": str(pk_int), "label": display_name})
        return rows

    def _clean_dispatch_soi_assignments(self, cleaned_data: dict) -> dict:
        """
        Parse optional ``assignment_soi`` POST list into ``dispatch_soi_assignments``.

        Empty list is always allowed (SOIs are optional). PKs are re-checked
        against the Admin/UIC pool. Subclasses can override exclusions.
        """
        raw_ids = _multi_value_list(self.data, "assignment_soi")
        if not raw_ids:
            cleaned_data["dispatch_soi_assignments"] = []
            return cleaned_data

        if len(raw_ids) != len(set(raw_ids)):
            raise ValidationError(_("The same SOI cannot be added twice."))

        parsed_ids: list[int] = []
        for pk_str in raw_ids:
            try:
                parsed_ids.append(int(pk_str))
            except (TypeError, ValueError) as exc:
                raise ValidationError(_("Invalid SOI selection.")) from exc

        allowed_sois = {
            s.pk: s for s in self._soi_pool_queryset().filter(pk__in=parsed_ids)
        }
        sois: list[Soi] = []
        for pk in parsed_ids:
            soi = allowed_sois.get(pk)
            if soi is None:
                raise ValidationError(
                    _("Unknown or inactive SOI selected for this unit."),
                )
            sois.append(soi)

        cleaned_data["dispatch_soi_assignments"] = sois
        return cleaned_data

    def volunteers_for_dispatch_json(self) -> list[dict[str, str]]:
        """
        Legacy JSON list of {value, label} for tests and any non-AJAX callers.

        Prefer the shared AJAX search endpoint in templates — embedding the
        full statewide Admin pool in ``json_script`` does not scale.
        """
        rows: list[dict[str, str]] = []
        for vol in self.volunteers_for_dispatch():
            rows.append({"value": str(vol.pk), "label": self._volunteer_label(vol)})
        return rows

    def selected_resource_chips(self, field_name: str) -> list[dict[str, str]]:
        """
        Bound-form chip seed data for a hidden multi-select (equipment / vehicles).

        Only loads the few posted PKs from the validation queryset — never the
        full statewide pool — so failed POSTs can redisplay chips cheaply.
        """
        if not self.is_bound:
            return []
        raw = _multi_value_list(self.data, field_name)
        parsed: list[int] = []
        for pk_str in raw:
            try:
                parsed.append(int(pk_str))
            except (TypeError, ValueError):
                continue
        if not parsed:
            return []
        field = self.fields.get(field_name)
        if field is None:
            return []
        # Query only the selected PKs against the scoped validation queryset.
        rows: list[dict[str, str]] = []
        for obj in field.queryset.filter(pk__in=parsed):
            rows.append({"value": str(obj.pk), "label": str(obj)})
        return rows

    @property
    def selected_equipment_chips(self) -> list[dict[str, str]]:
        """Template-safe chip seed for equipment (json_script)."""
        return self.selected_resource_chips("equipment_items")

    @property
    def selected_vehicle_chips(self) -> list[dict[str, str]]:
        """Template-safe chip seed for vehicles (json_script)."""
        return self.selected_resource_chips("vehicles")

    def assignment_role_choices_json(self) -> list[dict[str, str]]:
        """
        Per-row role dropdown options as plain dicts (v=value, l=label).

        Rendered via ``json_script`` for the same formatter-safety reason as
        :meth:`volunteers_for_dispatch_json`.
        """
        return [
            {"v": str(value), "l": str(label)}
            for value, label in self.assignment_role_choices
        ]

    def posted_dispatch_rows(self) -> list[dict[str, str]]:
        """
        After a failed POST, rebuild assignment rows so the user does not lose
        their volunteer picks (each dict: value=PK, label=name, role=role value).
        """
        if not self.is_bound:
            return []
        ids = _multi_value_list(self.data, "assignment_volunteer")
        roles = _multi_value_list(self.data, "assignment_role")
        rows: list[dict[str, str]] = []
        default_role = IncidentAssignmentRole.FIREFIGHTER
        for pk_str, role in zip_longest(ids, roles, fillvalue=""):
            if not pk_str:
                continue
            display_name = str(pk_str)
            try:
                pk_int = int(pk_str)
            except (TypeError, ValueError):
                rows.append(
                    {
                        "value": str(pk_str),
                        "label": display_name,
                        "role": role or default_role,
                    },
                )
                continue
            vol = Volunteer.objects.filter(pk=pk_int).select_related("unit").first()
            if vol is not None:
                # Reuse the same label rules as autocomplete (unit when multi-scope).
                display_name = self._volunteer_label(vol)
            rows.append(
                {
                    "value": str(pk_int),
                    "label": display_name,
                    "role": role or default_role,
                },
            )
        return rows

    def clean(self):
        """
        Build ``dispatch_assignments`` from POST lists ``assignment_volunteer``
        and ``assignment_role`` (same length, one role per volunteer).

        Volunteer PKs are re-checked against the Admin/UIC pool so crafted
        POSTs cannot enrol out-of-scope people.
        """
        cleaned_data = super().clean()

        if self._allow_unit_selection:
            selected_unit = cleaned_data.get("unit")
            if selected_unit != self._unit:
                raise ValidationError(
                    _("Select a unit before choosing its responders and resources."),
                )

        if self._unit is None:
            raise ValidationError(_("Cannot validate dispatch without a unit context."))

        raw_ids = _multi_value_list(self.data, "assignment_volunteer")
        raw_roles = _multi_value_list(self.data, "assignment_role")

        if len(raw_ids) != len(raw_roles):
            raise ValidationError(
                _("Each dispatched volunteer must have exactly one role selected."),
            )

        if not raw_ids:
            raise ValidationError(
                _("Add at least one volunteer to dispatch."),
            )

        if len(raw_ids) != len(set(raw_ids)):
            raise ValidationError(_("The same volunteer cannot be added twice."))

        valid_roles = {choice for choice, _label in IncidentAssignmentRole.choices}

        parsed_ids: list[int] = []
        for pk_str in raw_ids:
            try:
                parsed_ids.append(int(pk_str))
            except (TypeError, ValueError) as exc:
                raise ValidationError(_("Invalid volunteer selection.")) from exc

        # Same Admin/UIC scope as autocomplete — never trust client-only filters.
        allowed_volunteers = {
            v.pk: v
            for v in self._volunteer_pool_queryset().filter(pk__in=parsed_ids)
        }

        pairs: list[tuple[Volunteer, str]] = []
        for pk, role in zip(parsed_ids, raw_roles, strict=True):
            volunteer = allowed_volunteers.get(pk)
            if volunteer is None:
                raise ValidationError(
                    _("Unknown or inactive volunteer selected for this unit."),
                )
            if role not in valid_roles:
                raise ValidationError(_("Invalid role selection."))
            pairs.append((volunteer, role))

        cleaned_data["dispatch_assignments"] = pairs
        return self._clean_dispatch_soi_assignments(cleaned_data)


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT EDIT FORM
# ─────────────────────────────────────────────────────────────────────────────


class IncidentEditForm(IncidentDispatchForm):
    """
    Update an existing open incident and optionally dispatch *additional*
    volunteers, equipment, and vehicles.

    Typical use case: a flood response runs into day two and the Unit
    In-Charge needs to update the situation description and send more people
    without creating a duplicate incident record.

    Differences from IncidentDispatchForm:
      - Bound to an existing Incident instance (ModelForm update, not create).
      - New volunteer assignments are optional — the UIC may only edit text fields.
      - Volunteers / equipment / vehicles already linked to the incident are
        excluded from the pick-lists so duplicates cannot be added.
    """

    def __init__(
        self,
        *args,
        incident=None,
        unit=None,
        statewide_resources: bool = False,
        statewide_volunteers: bool | None = None,
        **kwargs,
    ):
        self._incident = incident
        # Forward statewide_resources so Admin edit can still add any responder /
        # equipment / vehicle from across the State.
        if statewide_volunteers is not None:
            statewide_resources = statewide_volunteers
        super().__init__(
            *args,
            unit=unit,
            allow_unit_selection=False,
            statewide_resources=statewide_resources,
            **kwargs,
        )

        if self.instance and self.instance.pk:
            if self.instance.start_time and not self.data:
                self.initial["start_time"] = self.instance.start_time.strftime(
                    "%Y-%m-%dT%H:%M",
                )
        elif not self.initial.get("start_time"):
            self.initial["start_time"] = timezone.now().strftime("%Y-%m-%dT%H:%M")

        if unit and incident:
            existing_equip_ids = incident.equipment_allocations.values_list(
                "equipment_id",
                flat=True,
            )
            self.fields["equipment_items"].queryset = self.fields[
                "equipment_items"
            ].queryset.exclude(pk__in=existing_equip_ids)

            existing_vehicle_ids = incident.vehicle_allocations.values_list(
                "vehicle_id",
                flat=True,
            )
            self.fields["vehicles"].queryset = self.fields["vehicles"].queryset.exclude(
                pk__in=existing_vehicle_ids,
            )

        self.fields["equipment_items"].label = _("Additional Equipment (optional)")
        self.fields["vehicles"].label = _("Additional Vehicles (optional)")

    def volunteers_for_dispatch(self):
        qs = super().volunteers_for_dispatch()
        if self._incident:
            assigned_ids = self._incident.assignments.values_list(
                "volunteer_id",
                flat=True,
            )
            qs = qs.exclude(pk__in=assigned_ids)
        return qs

    def sois_for_dispatch(self):
        """Exclude SOIs already assigned to this incident from the empty-state pool."""
        qs = super().sois_for_dispatch()
        if self._incident:
            assigned_ids = self._incident.soi_assignments.values_list(
                "soi_id",
                flat=True,
            )
            qs = qs.exclude(pk__in=assigned_ids)
        return qs

    def clean(self):
        cleaned_data = super(IncidentDispatchForm, self).clean()

        if self._unit is None:
            raise ValidationError(_("Cannot validate dispatch without a unit context."))

        raw_ids = _multi_value_list(self.data, "assignment_volunteer")
        raw_roles = _multi_value_list(self.data, "assignment_role")

        if len(raw_ids) != len(raw_roles):
            raise ValidationError(
                _("Each dispatched volunteer must have exactly one role selected."),
            )

        if len(raw_ids) != len(set(raw_ids)):
            raise ValidationError(_("The same volunteer cannot be added twice."))

        if not raw_ids:
            cleaned_data["dispatch_assignments"] = []
        else:
            valid_roles = {choice for choice, _label in IncidentAssignmentRole.choices}

            parsed_ids: list[int] = []
            for pk_str in raw_ids:
                try:
                    parsed_ids.append(int(pk_str))
                except (TypeError, ValueError) as exc:
                    raise ValidationError(_("Invalid volunteer selection.")) from exc

            if self._incident:
                already_assigned = set(
                    self._incident.assignments.values_list("volunteer_id", flat=True),
                )
                overlap = already_assigned.intersection(parsed_ids)
                if overlap:
                    raise ValidationError(
                        _(
                            "One or more selected volunteers are already assigned "
                            "to this incident.",
                        ),
                    )

            # Use the base pool (not volunteers_for_dispatch) so already-assigned
            # people hit the explicit overlap error above instead of "unknown".
            allowed_volunteers = {
                v.pk: v
                for v in self._volunteer_pool_queryset().filter(pk__in=parsed_ids)
            }

            pairs: list[tuple[Volunteer, str]] = []
            for pk, role in zip(parsed_ids, raw_roles, strict=True):
                volunteer = allowed_volunteers.get(pk)
                if volunteer is None:
                    raise ValidationError(
                        _("Unknown or inactive volunteer selected for this unit."),
                    )
                if role not in valid_roles:
                    raise ValidationError(_("Invalid role selection."))
                pairs.append((volunteer, role))

            cleaned_data["dispatch_assignments"] = pairs

        # SOI optional extras — reject already-assigned SOIs on this incident.
        raw_soi_ids = _multi_value_list(self.data, "assignment_soi")
        if raw_soi_ids and self._incident:
            parsed_soi: list[int] = []
            for pk_str in raw_soi_ids:
                try:
                    parsed_soi.append(int(pk_str))
                except (TypeError, ValueError) as exc:
                    raise ValidationError(_("Invalid SOI selection.")) from exc
            already_soi = set(
                self._incident.soi_assignments.values_list("soi_id", flat=True),
            )
            if already_soi.intersection(parsed_soi):
                raise ValidationError(
                    _(
                        "One or more selected SOIs are already assigned to this "
                        "incident.",
                    ),
                )

        return self._clean_dispatch_soi_assignments(cleaned_data)


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT REPORT FORM
# ─────────────────────────────────────────────────────────────────────────────


class IncidentReportForm(forms.ModelForm):
    """
    Form for filing the detailed post-incident report.

    Rendered on the Incident Report page after operations conclude.
    The Unit In-Charge:
      - writes the full narrative in 'final_report'
      - records the exact time the response ended in 'end_time'
      - sets the status to CLOSED (or keeps it OPEN if still ongoing)

    Media files (photos / videos) are handled by IncidentMediaUploadForm
    rendered below this form on the same page.
    """

    class Meta:
        model = Incident
        fields = ["final_report", "end_time", "status"]
        widgets = {
            # Large textarea — reports can be detailed multi-paragraph narratives.
            "final_report": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 12,
                    "placeholder": (
                        "Write the complete incident report:\n\n"
                        "1. Nature and scope of the incident\n"
                        "2. Actions taken by the response team\n"
                        "3. Resources utilised (personnel, equipment, vehicles)\n"
                        "4. Outcome and damage/casualty assessment\n"
                        "5. Handover / follow-up actions required\n"
                        "6. Recommendations"
                    ),
                }
            ),
            "end_time": forms.DateTimeInput(
                attrs={"class": "form-control", "type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
            "status": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        """
        Pre-populate end_time with the current time as a sensible default,
        and set the status initial value to CLOSED.
        """
        super().__init__(*args, **kwargs)

        # If the incident already has an end_time, show it in the field.
        # Otherwise default to now (the report is usually filed at the end).
        if self.instance and self.instance.end_time:
            self.initial["end_time"] = self.instance.end_time.strftime("%Y-%m-%dT%H:%M")
        else:
            self.initial["end_time"] = timezone.now().strftime("%Y-%m-%dT%H:%M")

        # Default the status dropdown to CLOSED unless already set.
        if not self.instance or self.instance.status != IncidentStatus.OPEN:
            pass  # keep existing status
        else:
            self.initial.setdefault("status", IncidentStatus.CLOSED)


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT MEDIA UPLOAD FORM
# ─────────────────────────────────────────────────────────────────────────────


class IncidentMediaUploadForm(forms.Form):
    """
    Standalone form for attaching one or more photo / video files
    to an existing Incident record.

    Why a separate form?
      Django ModelForms handle only a single FileField cleanly.  For
      multiple file uploads we use a plain Form with a single <input
      type="file" multiple> element, then collect all the uploaded files
      via  request.FILES.getlist("files")  in the view.

    The 'files' field itself is optional (required=False) so the report
    form can be submitted without any media if the user has no files.
    """

    files = forms.FileField(
        label=_("Attach Photos / Videos"),
        required=False,
        # Use our custom MultipleFileInput widget (defined at the top of this file)
        # which sets allow_multiple_selected=True to satisfy Django's check.
        # The view reads all uploaded files via request.FILES.getlist("files").
        widget=MultipleFileInput(
            attrs={
                "class": "form-control",
                "multiple": True,
                "accept": "image/jpeg,image/png,image/gif,video/mp4,video/webm",
            }
        ),
    )

    caption = forms.CharField(
        max_length=255,
        required=False,
        label=_("Caption (applied to all uploaded files)"),
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "e.g. 'Scene at arrival' or 'Team in action'…",
            }
        ),
    )


# Incident diary entries use a small ModelForm so timestamps and descriptions
# receive normal Django validation on both create and update. Ownership fields
# are intentionally absent: the view assigns the parent incident and author.
class IncidentLogForm(forms.ModelForm):
    """Create or update one chronological incident diary entry."""

    class Meta:
        model = IncidentLog
        fields = ["timestamp", "action_taken"]
        widgets = {
            "timestamp": forms.DateTimeInput(
                attrs={"class": "form-control", "type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
            "action_taken": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 5,
                    "placeholder": "Describe the action taken at this point…",
                },
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.initial["timestamp"] = self.instance.timestamp.strftime(
                "%Y-%m-%dT%H:%M",
            )
        else:
            self.initial.setdefault(
                "timestamp",
                timezone.now().strftime("%Y-%m-%dT%H:%M"),
            )
