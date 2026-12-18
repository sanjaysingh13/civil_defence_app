"""
Tests for incidents/forms.py

What we verify:
  - IncidentDispatchForm: at least one volunteer with role + duty dates + basis is required.
  - IncidentDispatchForm: equipment_items and vehicles are optional.
  - IncidentDispatchForm: querysets are scoped to the supplied unit —
    resources from another unit must not appear.
  - IncidentDispatchForm: valid complete submission passes validation.
  - IncidentReportForm: valid submission with all fields passes.
  - IncidentReportForm: final_report text is preserved.
"""

from __future__ import annotations

import pytest

from civil_defence_app.incidents.forms import IncidentDispatchForm
from civil_defence_app.incidents.forms import IncidentEditForm
from civil_defence_app.incidents.forms import IncidentReportForm
from civil_defence_app.incidents.models import DeploymentBasis
from civil_defence_app.incidents.models import IncidentAssignmentRole
from civil_defence_app.incidents.models import IncidentStatus

from .factories import EquipmentFactory
from .factories import IncidentFactory
from .factories import SoiFactory
from .factories import UnitFactory
from .factories import VehicleFactory
from .factories import VolunteerFactory

pytestmark = pytest.mark.django_db


class TestIncidentDispatchForm:
    """
    Tests for IncidentDispatchForm — the form a Unit In-Charge uses to log a
    new incident and dispatch resources.

    The form receives a `unit` kwarg from the view; it uses it to filter the
    volunteers / equipment / vehicles querysets to that unit only.
    """

    def _minimal_post_data(
        self,
        volunteer_pks: list[int],
        roles: list[str] | None = None,
        *,
        starts: list[str] | None = None,
        ends: list[str] | None = None,
        bases: list[str] | None = None,
    ) -> dict:
        """
        Helper that returns the minimum valid POST data for the dispatch form.
        Parallel lists mirror the dispatch template (role + duty dates + basis).
        """
        n = len(volunteer_pks)
        if roles is None:
            roles = [IncidentAssignmentRole.FIREFIGHTER for _ in volunteer_pks]
        if starts is None:
            starts = ["2026-03-27"] * n
        if ends is None:
            ends = [""] * n
        if bases is None:
            bases = [DeploymentBasis.QRT] * n
        return {
            "title": "Flash flood near river bank",
            "incident_type": "FLOOD",
            "assignment_volunteer": [str(pk) for pk in volunteer_pks],
            "assignment_role": list(roles),
            "assignment_start": list(starts),
            "assignment_end": list(ends),
            "assignment_basis": list(bases),
        }

    def test_volunteers_required_when_empty(self):
        """
        Submitting the form without any assignment pair must fail validation
        (clean() raises a non-field error).
        """
        unit = UnitFactory.create()
        VolunteerFactory.create(unit=unit)
        data = self._minimal_post_data(volunteer_pks=[])
        form = IncidentDispatchForm(data=data, unit=unit)
        assert not form.is_valid()
        assert "__all__" in form.errors

    def test_valid_form_with_volunteers_only(self):
        """
        Selecting at least one volunteer (no equipment, no vehicles) must
        pass validation because equipment_items and vehicles are optional.
        """
        unit = UnitFactory.create()
        volunteer = VolunteerFactory.create(unit=unit)
        data = self._minimal_post_data(volunteer_pks=[volunteer.pk])
        form = IncidentDispatchForm(data=data, unit=unit)
        assert form.is_valid(), form.errors
        pairs = form.cleaned_data["dispatch_assignments"]
        assert len(pairs) == 1
        assert pairs[0].volunteer == volunteer
        assert pairs[0].role == IncidentAssignmentRole.FIREFIGHTER
        assert pairs[0].start_date.isoformat() == "2026-03-27"
        assert pairs[0].end_date is None
        assert pairs[0].deployment_basis == DeploymentBasis.QRT

    def test_equipment_is_optional(self):
        """
        Omitting equipment_items from the POST data must NOT cause a
        validation error — the field has required=False.
        """
        unit = UnitFactory.create()
        volunteer = VolunteerFactory.create(unit=unit)
        EquipmentFactory.create(unit=unit)
        data = self._minimal_post_data(volunteer_pks=[volunteer.pk])
        form = IncidentDispatchForm(data=data, unit=unit)
        assert form.is_valid(), form.errors
        assert list(form.cleaned_data["equipment_items"]) == []

    def test_vehicles_is_optional(self):
        """
        Omitting vehicles from the POST data must NOT cause a validation
        error — the field has required=False.
        """
        unit = UnitFactory.create()
        volunteer = VolunteerFactory.create(unit=unit)
        VehicleFactory.create(unit=unit)
        data = self._minimal_post_data(volunteer_pks=[volunteer.pk])
        form = IncidentDispatchForm(data=data, unit=unit)
        assert form.is_valid(), form.errors
        assert list(form.cleaned_data["vehicles"]) == []

    def test_volunteers_queryset_scoped_to_unit(self):
        """
        Volunteers from another unit must be rejected in clean() even if
        their PKs are posted.
        """
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        volunteer_b = VolunteerFactory.create(unit=unit_b)
        VolunteerFactory.create(unit=unit_a)
        data = self._minimal_post_data(volunteer_pks=[volunteer_b.pk])
        form = IncidentDispatchForm(data=data, unit=unit_a)
        assert not form.is_valid()
        assert "__all__" in form.errors

    def test_parent_unit_may_dispatch_child_resources(self):
        """
        Parent HQ owning unit expands resource scope to child units.

        The incident still belongs to HQ; volunteers / equipment / vehicles
        may come from any managed unit in the tree.
        """
        hq = UnitFactory.create(name="Dispatch HQ")
        child = UnitFactory.create(name="Dispatch Child", parent=hq)
        volunteer = VolunteerFactory.create(unit=child, name="Child Vol")
        equipment = EquipmentFactory.create(unit=child)
        vehicle = VehicleFactory.create(unit=child)
        unrelated = UnitFactory.create(name="Other District")
        outsider = VolunteerFactory.create(unit=unrelated)

        data = {
            "title": "Multi-unit dispatch",
            "incident_type": "FLOOD",
            "assignment_volunteer": [str(volunteer.pk)],
            "assignment_role": [IncidentAssignmentRole.FIREFIGHTER],
            "assignment_start": ["2026-03-27"],
            "assignment_end": [""],
            "assignment_basis": ["QRT"],
            "equipment_items": [equipment.pk],
            "vehicles": [vehicle.pk],
        }
        form = IncidentDispatchForm(data=data, unit=hq)
        assert form.is_valid(), form.errors
        rows = form.cleaned_data["dispatch_assignments"]
        assert len(rows) == 1
        assert rows[0].volunteer == volunteer
        assert rows[0].role == IncidentAssignmentRole.FIREFIGHTER
        assert equipment in form.cleaned_data["equipment_items"]
        assert vehicle in form.cleaned_data["vehicles"]

        # Sibling / unrelated units stay out of UIC (non-statewide) scope.
        bad = self._minimal_post_data(volunteer_pks=[outsider.pk])
        bad_form = IncidentDispatchForm(data=bad, unit=hq)
        assert not bad_form.is_valid()

        # Autocomplete labels include the child unit name when scope > 1.
        labels = {row["label"] for row in form.volunteers_for_dispatch_json()}
        assert any("Dispatch Child" in label for label in labels)

    def test_admin_statewide_may_dispatch_any_resources(self):
        """
        Admin (statewide_resources=True) may assign volunteers, equipment, and
        vehicles from any unit while the incident still belongs to the owning unit.
        """
        owning = UnitFactory.create(name="Owning Unit Admin")
        other = UnitFactory.create(name="Other Unit Admin")
        volunteer_other = VolunteerFactory.create(unit=other, name="Remote Vol")
        equipment_other = EquipmentFactory.create(unit=other)
        vehicle_other = VehicleFactory.create(unit=other)

        data = {
            "title": "HQ multi-unit deployment",
            "incident_type": "FLOOD",
            "unit": owning.pk,
            "assignment_volunteer": [str(volunteer_other.pk)],
            "assignment_role": [IncidentAssignmentRole.FIREFIGHTER],
            "assignment_start": ["2026-03-27"],
            "assignment_end": [""],
            "assignment_basis": ["QRT"],
            "equipment_items": [equipment_other.pk],
            "vehicles": [vehicle_other.pk],
        }
        form = IncidentDispatchForm(
            data=data,
            unit=owning,
            allow_unit_selection=True,
            statewide_resources=True,
        )
        assert form.is_valid(), form.errors
        rows = form.cleaned_data["dispatch_assignments"]
        assert len(rows) == 1
        assert rows[0].volunteer == volunteer_other
        assert rows[0].role == IncidentAssignmentRole.FIREFIGHTER
        assert equipment_other in form.cleaned_data["equipment_items"]
        assert vehicle_other in form.cleaned_data["vehicles"]
        # Statewide pools must include the foreign unit's gear in the queryset.
        assert equipment_other in form.fields["equipment_items"].queryset
        assert vehicle_other in form.fields["vehicles"].queryset

    def test_uic_cannot_dispatch_foreign_equipment_or_vehicle(self):
        """UIC managed-tree scope rejects equipment/vehicles outside the tree."""
        unit = UnitFactory.create()
        other = UnitFactory.create()
        volunteer = VolunteerFactory.create(unit=unit)
        foreign_equip = EquipmentFactory.create(unit=other)
        foreign_vehicle = VehicleFactory.create(unit=other)
        data = {
            "title": "Local only",
            "incident_type": "FLOOD",
            "assignment_volunteer": [str(volunteer.pk)],
            "assignment_role": [IncidentAssignmentRole.FIREFIGHTER],
            "assignment_start": ["2026-03-27"],
            "assignment_end": [""],
            "assignment_basis": ["QRT"],
            "equipment_items": [foreign_equip.pk],
            "vehicles": [foreign_vehicle.pk],
        }
        form = IncidentDispatchForm(data=data, unit=unit)
        assert not form.is_valid()
        assert "equipment_items" in form.errors or "vehicles" in form.errors

    def test_child_unit_cannot_dispatch_parent_or_sibling_volunteers(self):
        """Subunit UIC scope stays local — no climb to parent or siblings."""
        hq = UnitFactory.create(name="Child Scope HQ")
        csa = UnitFactory.create(name="Child Scope CSA", parent=hq)
        nsa = UnitFactory.create(name="Child Scope NSA", parent=hq)
        hq_vol = VolunteerFactory.create(unit=hq)
        nsa_vol = VolunteerFactory.create(unit=nsa)

        for foreign in (hq_vol, nsa_vol):
            data = self._minimal_post_data(volunteer_pks=[foreign.pk])
            form = IncidentDispatchForm(data=data, unit=csa)
            assert not form.is_valid()

    def test_inactive_volunteers_excluded(self):
        """
        Inactive volunteers (is_active=False) must not be deployable.
        """
        unit = UnitFactory.create()
        inactive = VolunteerFactory.create(unit=unit, is_active=False)
        data = self._minimal_post_data(volunteer_pks=[inactive.pk])
        form = IncidentDispatchForm(data=data, unit=unit)
        assert not form.is_valid()
        assert "__all__" in form.errors

    def test_form_without_unit_has_empty_querysets(self):
        """
        When no unit is passed (unit=None), equipment and vehicle querysets
        stay empty; volunteers_for_dispatch() is empty.
        """
        form = IncidentDispatchForm(unit=None)
        assert form.volunteers_for_dispatch().count() == 0
        assert form.fields["equipment_items"].queryset.count() == 0
        assert form.fields["vehicles"].queryset.count() == 0

    def test_valid_form_with_all_resources(self):
        """
        Selecting volunteers + equipment + vehicles all from the same unit
        must pass validation end-to-end and surface the correct objects in
        cleaned_data.
        """
        unit = UnitFactory.create()
        volunteer = VolunteerFactory.create(unit=unit)
        equipment = EquipmentFactory.create(unit=unit)
        vehicle = VehicleFactory.create(unit=unit)
        data = {
            "title": "Building collapse",
            "incident_type": "COLLAPSE",
            "assignment_volunteer": [str(volunteer.pk)],
            "assignment_role": [IncidentAssignmentRole.CUTTER],
            "assignment_start": ["2026-03-27"],
            "assignment_end": [""],
            "assignment_basis": ["QRT"],
            "equipment_items": [equipment.pk],
            "vehicles": [vehicle.pk],
        }
        form = IncidentDispatchForm(data=data, unit=unit)
        assert form.is_valid(), form.errors
        rows = form.cleaned_data["dispatch_assignments"]
        assert len(rows) == 1
        assert rows[0].volunteer == volunteer
        assert rows[0].role == IncidentAssignmentRole.CUTTER
        assert equipment in form.cleaned_data["equipment_items"]
        assert vehicle in form.cleaned_data["vehicles"]


class TestIncidentReportForm:
    """
    Tests for IncidentReportForm — the form used to file the post-incident
    detailed report.
    """

    def test_valid_report_form(self):
        """
        Submitting final_report text, a valid end_time, and a status value
        must result in a valid form with no errors.
        """
        incident = IncidentFactory.create()
        data = {
            "final_report": "Full narrative of response operations.",
            "end_time": "2026-03-27T14:30",
            "status": IncidentStatus.CLOSED,
        }
        form = IncidentReportForm(data=data, instance=incident)
        assert form.is_valid(), form.errors

    def test_final_report_preserved_in_cleaned_data(self):
        """
        The text entered in final_report must come back unchanged in
        cleaned_data after successful validation.
        """
        incident = IncidentFactory.create()
        report_text = "Detailed narrative: flood affected 50 households."
        data = {
            "final_report": report_text,
            "end_time": "2026-03-27T14:30",
            "status": IncidentStatus.CLOSED,
        }
        form = IncidentReportForm(data=data, instance=incident)
        assert form.is_valid()
        assert form.cleaned_data["final_report"] == report_text

    def test_empty_final_report_is_allowed(self):
        """
        final_report has blank=True on the model, so leaving it empty must
        NOT cause a validation error — a partial save is permitted.
        """
        incident = IncidentFactory.create()
        data = {
            "final_report": "",
            "end_time": "2026-03-27T14:30",
            "status": IncidentStatus.OPEN,
        }
        form = IncidentReportForm(data=data, instance=incident)
        assert form.is_valid(), form.errors


class TestIncidentEditForm:
    """Tests for IncidentEditForm — update open incident + optional extra dispatch."""

    def test_volunteers_optional_on_edit(self):
        unit = UnitFactory.create()
        incident = IncidentFactory.create(unit=unit)
        data = {
            "title": "Updated title",
            "incident_type": "FLOOD",
            "assignment_volunteer": [],
            "assignment_role": [],
            "assignment_start": [],
            "assignment_end": [],
            "assignment_basis": [],
        }
        form = IncidentEditForm(data=data, instance=incident, incident=incident, unit=unit)
        assert form.is_valid(), form.errors

    def test_already_assigned_volunteers_remain_in_dispatch_pool(self):
        """
        Edit form keeps already-assigned volunteers available so a recalled
        person can be redeployed (new duty period on the same assignment).
        """
        unit = UnitFactory.create()
        incident = IncidentFactory.create(unit=unit)
        assigned = VolunteerFactory.create(unit=unit)
        available = VolunteerFactory.create(unit=unit)
        from civil_defence_app.incidents.models import IncidentAssignment

        IncidentAssignment.objects.create(
            incident=incident,
            volunteer=assigned,
            role=IncidentAssignmentRole.FIREFIGHTER,
        )
        form = IncidentEditForm(instance=incident, incident=incident, unit=unit)
        volunteer_pks = set(form.volunteers_for_dispatch().values_list("pk", flat=True))
        assert assigned.pk in volunteer_pks
        assert available.pk in volunteer_pks

    def test_redeploy_already_assigned_volunteer_appends_period(self):
        """
        Posting an already-assigned volunteer on edit is valid and marks the
        row as append_period_only (role/basis on the parent stay unchanged).
        """
        unit = UnitFactory.create()
        incident = IncidentFactory.create(unit=unit)
        assigned = VolunteerFactory.create(unit=unit)
        from civil_defence_app.incidents.models import IncidentAssignment

        IncidentAssignment.objects.create(
            incident=incident,
            volunteer=assigned,
            role=IncidentAssignmentRole.FIREFIGHTER,
        )
        data = {
            "title": incident.title,
            "incident_type": incident.incident_type,
            "assignment_volunteer": [str(assigned.pk)],
            "assignment_role": [IncidentAssignmentRole.DRIVER],
            "assignment_start": ["2026-04-01"],
            "assignment_end": ["2026-04-05"],
            "assignment_basis": ["EXTRAORDINARY"],
        }
        form = IncidentEditForm(data=data, instance=incident, incident=incident, unit=unit)
        assert form.is_valid(), form.errors
        rows = form.cleaned_data["dispatch_assignments"]
        assert len(rows) == 1
        assert rows[0].volunteer == assigned
        assert rows[0].append_period_only is True
        assert rows[0].start_date.isoformat() == "2026-04-01"
        assert rows[0].end_date.isoformat() == "2026-04-05"


class TestIncidentSoiDispatch:
    """SOI multi-select on dispatch: optional, same Admin/UIC scoping as volunteers."""

    def test_sois_optional_when_volunteers_present(self):
        unit = UnitFactory.create()
        volunteer = VolunteerFactory.create(unit=unit)
        SoiFactory.create(unit=unit)
        data = {
            "title": "Flood with volunteers only",
            "incident_type": "FLOOD",
            "assignment_volunteer": [str(volunteer.pk)],
            "assignment_role": [IncidentAssignmentRole.FIREFIGHTER],
            "assignment_start": ["2026-03-27"],
            "assignment_end": [""],
            "assignment_basis": ["QRT"],
        }
        form = IncidentDispatchForm(data=data, unit=unit)
        assert form.is_valid(), form.errors
        assert form.cleaned_data["dispatch_soi_assignments"] == []

    def test_uic_cannot_assign_foreign_soi(self):
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        volunteer = VolunteerFactory.create(unit=unit_a)
        foreign_soi = SoiFactory.create(unit=unit_b)
        data = {
            "title": "Foreign SOI attempt",
            "incident_type": "FLOOD",
            "assignment_volunteer": [str(volunteer.pk)],
            "assignment_role": [IncidentAssignmentRole.FIREFIGHTER],
            "assignment_start": ["2026-03-27"],
            "assignment_end": [""],
            "assignment_basis": ["QRT"],
            "assignment_soi": [str(foreign_soi.pk)],
        }
        form = IncidentDispatchForm(data=data, unit=unit_a)
        assert not form.is_valid()
        assert "__all__" in form.errors

    def test_parent_uic_may_assign_child_soi(self):
        hq = UnitFactory.create(name="SOI Dispatch HQ")
        child = UnitFactory.create(name="SOI Dispatch Child", parent=hq)
        volunteer = VolunteerFactory.create(unit=hq)
        child_soi = SoiFactory.create(unit=child, name="Child Commander")
        data = {
            "title": "Multi-unit SOI",
            "incident_type": "FLOOD",
            "assignment_volunteer": [str(volunteer.pk)],
            "assignment_role": [IncidentAssignmentRole.FIREFIGHTER],
            "assignment_start": ["2026-03-27"],
            "assignment_end": [""],
            "assignment_basis": ["QRT"],
            "assignment_soi": [str(child_soi.pk)],
        }
        form = IncidentDispatchForm(data=data, unit=hq)
        assert form.is_valid(), form.errors
        assert form.cleaned_data["dispatch_soi_assignments"] == [child_soi]

    def test_admin_statewide_may_assign_any_soi(self):
        owning = UnitFactory.create()
        other = UnitFactory.create()
        volunteer = VolunteerFactory.create(unit=owning)
        remote_soi = SoiFactory.create(unit=other, name="Remote SOI")
        data = {
            "title": "Admin SOI dispatch",
            "incident_type": "FLOOD",
            "unit": owning.pk,
            "assignment_volunteer": [str(volunteer.pk)],
            "assignment_role": [IncidentAssignmentRole.FIREFIGHTER],
            "assignment_start": ["2026-03-27"],
            "assignment_end": [""],
            "assignment_basis": ["QRT"],
            "assignment_soi": [str(remote_soi.pk)],
        }
        form = IncidentDispatchForm(
            data=data,
            unit=owning,
            allow_unit_selection=True,
            statewide_resources=True,
        )
        assert form.is_valid(), form.errors
        assert form.cleaned_data["dispatch_soi_assignments"] == [remote_soi]
