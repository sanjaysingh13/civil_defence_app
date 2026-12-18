"""
Tests for personnel/views.py

Views covered:
  VolunteerListView, VolunteerDetailView,
  VolunteerCreateView, VolunteerUpdateView, VolunteerDeRosterView (POST),
  VolunteerReinstateView (POST), and office-duty CSV views.

Unit list/detail live in civil_defence_app.units (see units/tests/).
"""

from __future__ import annotations

import csv
from datetime import date
from datetime import datetime
from io import StringIO

import pytest
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from civil_defence_app.incidents.models import IncidentAssignment
from civil_defence_app.incidents.models import IncidentAssignmentRole
from civil_defence_app.incidents.tests.factories import AdminUserFactory
from civil_defence_app.incidents.tests.factories import IncidentFactory
from civil_defence_app.incidents.tests.factories import UICUserFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory
from civil_defence_app.personnel.models import OfficeDutyMonthSubmission
from civil_defence_app.personnel.models import Volunteer
from civil_defence_app.personnel.models import VolunteerOfficeDutyMonth
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingSyllabusItem
from civil_defence_app.training.tests.factories import TrainingFactory
from civil_defence_app.training.tests.factories import TrainingInstanceFactory
from civil_defence_app.users.models import User
from civil_defence_app.users.models import UserRole

pytestmark = pytest.mark.django_db


def _login(user) -> Client:
    c = Client()
    c.login(username=user.username, password="testpass123")
    return c


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER LIST VIEW
# ─────────────────────────────────────────────────────────────────────────────


class TestVolunteerListView:
    url = reverse("personnel:volunteer-list")

    def test_unauthenticated_redirects(self):
        """Anonymous visitors must be redirected to login."""
        response = Client().get(self.url)
        assert response.status_code == 302

    def test_authenticated_gets_200(self):
        """Any logged-in user may view the volunteer list."""
        uic = UICUserFactory.create()
        response = _login(uic).get(self.url)
        assert response.status_code == 200

    def test_active_volunteer_appears(self):
        """Active volunteers must appear in the list."""
        uic = UICUserFactory.create()
        vol = VolunteerFactory.create(name="Ramesh Kumar", is_active=True)
        response = _login(uic).get(self.url)
        assert "Ramesh Kumar" in response.content.decode()

    def test_inactive_volunteer_excluded(self):
        """
        The view filters is_active=True, so inactive volunteers must NOT
        appear in the default list even if they exist in the database.
        """
        uic = UICUserFactory.create()
        VolunteerFactory.create(name="Deactivated Person", is_active=False)
        response = _login(uic).get(self.url)
        assert "Deactivated Person" not in response.content.decode()

    def test_filter_by_unit(self):
        """
        ?unit=<pk> must show only volunteers from that unit.
        Volunteers from other units must not appear.
        """
        uic = UICUserFactory.create()
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        vol_a = VolunteerFactory.create(unit=unit_a, name="Vol from A")
        VolunteerFactory.create(unit=unit_b, name="Vol from B")
        response = _login(uic).get(self.url, {"unit": unit_a.pk})
        content = response.content.decode()
        assert vol_a.name in content
        assert "Vol from B" not in content

    def test_filter_by_gender(self):
        """
        ?gender=F must show only female volunteers; male volunteers must be
        excluded from the filtered result.
        """
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        VolunteerFactory.create(unit=unit, name="Male Vol", gender="M")
        female = VolunteerFactory.create(unit=unit, name="Female Vol", gender="F")
        response = _login(uic).get(self.url, {"gender": "F"})
        content = response.content.decode()
        assert female.name in content
        assert "Male Vol" not in content

    def test_search_by_name(self):
        """
        ?q=<term> performs a case-insensitive substring search on the
        volunteer name column.
        """
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        VolunteerFactory.create(unit=unit, name="Sunita Devi")
        VolunteerFactory.create(unit=unit, name="Rajesh Gupta")
        response = _login(uic).get(self.url, {"q": "sunita"})
        content = response.content.decode()
        assert "Sunita Devi" in content
        assert "Rajesh Gupta" not in content

    def test_experience_search_matches_incident_role_label(self):
        """
        ?experience=diver finds a volunteer deployed as Scuba Diver.

        The role is stored as the code SCUBA_DIVER. The search still has to
        match the words an operator types ("diver"), and it must leave out
        volunteers whose incidents never mention that text.
        """
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        diver = VolunteerFactory.create(unit=unit, name="Anil Diver Match")
        other = VolunteerFactory.create(unit=unit, name="Bina Firefighter")
        dive_incident = IncidentFactory.create(unit=unit, title="River rescue")
        fire_incident = IncidentFactory.create(unit=unit, title="Market blaze")
        IncidentAssignment.objects.create(
            incident=dive_incident,
            volunteer=diver,
            role=IncidentAssignmentRole.SCUBA_DIVER,
        )
        IncidentAssignment.objects.create(
            incident=fire_incident,
            volunteer=other,
            role=IncidentAssignmentRole.FIREFIGHTER,
        )
        response = _login(uic).get(self.url, {"experience": "DiVeR"})
        content = response.content.decode()
        assert "Anil Diver Match" in content
        assert "Bina Firefighter" not in content
        assert 'value="DiVeR"' in content

    def test_experience_search_matches_incident_title(self):
        """A volunteer on an incident whose title contains the text is included."""
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        deployed = VolunteerFactory.create(unit=unit, name="Chandan On Dive Call")
        bystander = VolunteerFactory.create(unit=unit, name="Deepa Other Call")
        IncidentAssignment.objects.create(
            incident=IncidentFactory.create(unit=unit, title="Missing diver at ghat"),
            volunteer=deployed,
            role=IncidentAssignmentRole.RESCUE,
        )
        IncidentAssignment.objects.create(
            incident=IncidentFactory.create(unit=unit, title="Road accident"),
            volunteer=bystander,
            role=IncidentAssignmentRole.FIRST_AID,
        )
        response = _login(uic).get(self.url, {"experience": "diver"})
        content = response.content.decode()
        assert "Chandan On Dive Call" in content
        assert "Deepa Other Call" not in content

    def test_experience_search_matches_training_name(self):
        """Attendance on a programme whose name contains the text is included."""
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        trained = VolunteerFactory.create(unit=unit, name="Esha Dive Trainee")
        other = VolunteerFactory.create(unit=unit, name="Farhan Fire Trainee")
        dive_batch = TrainingInstanceFactory.create(
            training=TrainingFactory.create(name="Scuba Diver Course"),
            unit=unit,
            location="Pool",
            notes="",
        )
        fire_batch = TrainingInstanceFactory.create(
            training=TrainingFactory.create(name="Fire Fighting Course"),
            unit=unit,
            location="Ground",
            notes="",
        )
        TrainingAttendance.objects.create(
            volunteer=trained,
            training_instance=dive_batch,
        )
        TrainingAttendance.objects.create(
            volunteer=other,
            training_instance=fire_batch,
        )
        response = _login(uic).get(self.url, {"experience": "diver"})
        content = response.content.decode()
        assert "Esha Dive Trainee" in content
        assert "Farhan Fire Trainee" not in content

    def test_experience_search_matches_syllabus_and_raw_training_text(self):
        """
        The word can live in a syllabus subject, or in the raw special-training
        paragraph imported onto the volunteer, with no structured attendance.
        """
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        from_syllabus = VolunteerFactory.create(unit=unit, name="Gita Syllabus Diver")
        from_raw = VolunteerFactory.create(
            unit=unit,
            name="Hari Raw Training",
            special_training_details="1. Scuba diver certificate",
        )
        VolunteerFactory.create(unit=unit, name="Indra Unrelated")
        programme = TrainingFactory.create(name="Water Operations Batch")
        TrainingSyllabusItem.objects.create(
            training=programme,
            subject="Open-water diver drills",
            sort_order=1,
        )
        batch = TrainingInstanceFactory.create(
            training=programme,
            unit=unit,
            location="Lake",
            notes="",
        )
        TrainingAttendance.objects.create(
            volunteer=from_syllabus,
            training_instance=batch,
        )
        response = _login(uic).get(self.url, {"experience": "diver"})
        content = response.content.decode()
        assert from_syllabus.name in content
        assert from_raw.name in content
        assert "Indra Unrelated" not in content

    def test_context_has_units_for_filter_dropdown(self):
        """
        The template needs `units` in the context to render the unit filter
        dropdown — verify it's present and contains Unit objects.
        """
        uic = UICUserFactory.create()
        UnitFactory.create()
        response = _login(uic).get(self.url)
        assert "units" in response.context
        assert response.context["units"].count() >= 1


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER DETAIL VIEW
# ─────────────────────────────────────────────────────────────────────────────


class TestVolunteerDetailView:
    def test_authenticated_gets_200(self):
        """Any logged-in user may view a volunteer's detail card."""
        uic = UICUserFactory.create()
        vol = VolunteerFactory.create()
        url = reverse("personnel:volunteer-detail", kwargs={"pk": vol.pk})
        response = _login(uic).get(url)
        assert response.status_code == 200

    def test_volunteer_name_in_detail(self):
        """The volunteer's name must appear on the detail page."""
        uic = UICUserFactory.create()
        vol = VolunteerFactory.create(name="Priya Sharma")
        url = reverse("personnel:volunteer-detail", kwargs={"pk": vol.pk})
        response = _login(uic).get(url)
        assert "Priya Sharma" in response.content.decode()

    def test_nonexistent_volunteer_returns_404(self):
        """Non-existent volunteer PK must return HTTP 404."""
        uic = UICUserFactory.create()
        url = reverse("personnel:volunteer-detail", kwargs={"pk": 999999})
        response = _login(uic).get(url)
        assert response.status_code == 404

    def test_service_log_shows_incident_deployment(self):
        """
        Incident assignments appear in the service log section with the incident title.
        """
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit)
        inc = IncidentFactory.create(unit=unit, title="Service Log Flood Event")
        inc.start_time = timezone.make_aware(datetime(2026, 1, 10, 8, 0, 0))
        inc.end_time = timezone.make_aware(datetime(2026, 1, 12, 18, 0, 0))
        inc.save()
        IncidentAssignment.objects.create(incident=inc, volunteer=vol)
        from civil_defence_app.incidents.models import IncidentAssignmentPeriod

        assignment = vol.incident_assignments.get(incident=inc)
        IncidentAssignmentPeriod.objects.create(
            assignment=assignment,
            start_date=inc.start_time.date(),
            end_date=inc.end_time.date(),
        )
        url = reverse("personnel:volunteer-detail", kwargs={"pk": vol.pk})
        response = _login(uic).get(url)
        assert response.status_code == 200
        html = response.content.decode()
        assert "Service Log Flood Event" in html
        assert "Days served by calendar year" in html

    def test_service_log_shows_office_duty_assigned_by(self):
        """
        Monthly office-duty rows must show who assigned them (UIC or Admin),
        just as incident deployments show IncidentAssignment.assigned_by.
        """
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit, name="Akibuddin Mondal")
        vol = VolunteerFactory.create(unit=unit, name="Goutam Bhandari")
        VolunteerOfficeDutyMonth.objects.create(
            volunteer=vol,
            year=2026,
            month=3,
            days_worked=29,
            recorded_by=uic,
        )
        url = reverse("personnel:volunteer-detail", kwargs={"pk": vol.pk})
        response = _login(uic).get(url)
        assert response.status_code == 200
        html = response.content.decode()
        assert "Assigned by" in html
        assert "Office duty — Mar 2026 (29 days)" in html
        assert "Akibuddin Mondal" in html

    def test_volunteer_detail_links_csv_for_owning_uic(self):
        """Owning UIC sees link to monthly office-duty CSV workflow."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit)
        url = reverse("personnel:volunteer-detail", kwargs={"pk": vol.pk})
        response = _login(uic).get(url)
        assert response.status_code == 200
        assert "/personnel/office-duty/" in response.content.decode()


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER DE-ROSTER (POST)
# ─────────────────────────────────────────────────────────────────────────────


class TestVolunteerDeRosterView:
    """POST personnel:volunteer-deroster — Admin/UIC-only; date + reason required."""

    def test_unauthenticated_redirects_to_login(self):
        vol = VolunteerFactory.create(is_active=True)
        url = reverse("personnel:volunteer-deroster", kwargs={"pk": vol.pk})
        r = Client().post(
            url,
            {"derostered_on": "2026-04-01", "deroster_reason": "Test reason here"},
        )
        assert r.status_code == 302
        assert "login" in r["Location"]

    def test_uic_own_unit_derosters_volunteer(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit, is_active=True)
        url = reverse("personnel:volunteer-deroster", kwargs={"pk": vol.pk})
        r = _login(uic).post(
            url,
            {
                "derostered_on": "2026-04-01",
                "deroster_reason": "Retirement age reached",
            },
        )
        assert r.status_code == 302
        vol.refresh_from_db()
        assert vol.is_active is False
        assert vol.deroster_reason == "Retirement age reached"
        assert vol.derostered_on.isoformat() == "2026-04-01"

    def test_uic_other_unit_gets_403(self):
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit_a)
        vol = VolunteerFactory.create(unit=unit_b, is_active=True)
        url = reverse("personnel:volunteer-deroster", kwargs={"pk": vol.pk})
        r = _login(uic).post(
            url,
            {"derostered_on": "2026-04-01", "deroster_reason": "Should not apply"},
        )
        assert r.status_code == 403
        vol.refresh_from_db()
        assert vol.is_active is True

    def test_admin_can_deroster_any_unit(self):
        admin = AdminUserFactory.create()
        vol = VolunteerFactory.create(is_active=True)
        url = reverse("personnel:volunteer-deroster", kwargs={"pk": vol.pk})
        r = _login(admin).post(
            url,
            {
                "derostered_on": "2026-03-15",
                "deroster_reason": "Transferred out of district",
            },
        )
        assert r.status_code == 302
        vol.refresh_from_db()
        assert vol.is_active is False

    def test_volunteer_user_role_gets_403(self):
        unit = UnitFactory.create()
        vol_user = User.objects.create(
            username="vol_only2", role=UserRole.VOLUNTEER, unit=unit
        )
        vol_user.set_password("testpass123")
        vol_user.save()
        vol = VolunteerFactory.create(unit=unit, is_active=True)
        url = reverse("personnel:volunteer-deroster", kwargs={"pk": vol.pk})
        r = _login(vol_user).post(
            url,
            {"derostered_on": "2026-04-01", "deroster_reason": "Invalid attempt"},
        )
        assert r.status_code == 403

    def test_already_inactive_redirects_without_change(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit, is_active=False)
        url = reverse("personnel:volunteer-deroster", kwargs={"pk": vol.pk})
        r = _login(uic).post(
            url,
            {"derostered_on": "2026-04-01", "deroster_reason": "Again"},
        )
        assert r.status_code == 302
        vol.refresh_from_db()
        assert vol.is_active is False


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER REINSTATE (POST)
# ─────────────────────────────────────────────────────────────────────────────


class TestVolunteerReinstateView:
    """POST personnel:volunteer-reinstate — same auth as de-roster; clears audit fields."""

    def test_unauthenticated_redirects_to_login(self):
        vol = VolunteerFactory.create(is_active=False)
        url = reverse("personnel:volunteer-reinstate", kwargs={"pk": vol.pk})
        r = Client().post(url, {})
        assert r.status_code == 302
        assert "login" in r["Location"]

    def test_uic_reinstates_own_unit_volunteer(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(
            unit=unit,
            is_active=False,
            derostered_on="2026-01-15",
            deroster_reason="Left district",
        )
        url = reverse("personnel:volunteer-reinstate", kwargs={"pk": vol.pk})
        r = _login(uic).post(url, {})
        assert r.status_code == 302
        vol.refresh_from_db()
        assert vol.is_active is True
        assert vol.derostered_on is None
        assert vol.deroster_reason == ""

    def test_uic_other_unit_gets_403(self):
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit_a)
        vol = VolunteerFactory.create(unit=unit_b, is_active=False)
        url = reverse("personnel:volunteer-reinstate", kwargs={"pk": vol.pk})
        r = _login(uic).post(url, {})
        assert r.status_code == 403
        vol.refresh_from_db()
        assert vol.is_active is False

    def test_already_active_redirects_without_change(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit, is_active=True)
        url = reverse("personnel:volunteer-reinstate", kwargs={"pk": vol.pk})
        r = _login(uic).post(url, {})
        assert r.status_code == 302
        vol.refresh_from_db()
        assert vol.is_active is True

    def test_volunteer_user_role_gets_403(self):
        unit = UnitFactory.create()
        vol_user = User.objects.create(
            username="vol_only3", role=UserRole.VOLUNTEER, unit=unit
        )
        vol_user.set_password("testpass123")
        vol_user.save()
        vol = VolunteerFactory.create(unit=unit, is_active=False)
        url = reverse("personnel:volunteer-reinstate", kwargs={"pk": vol.pk})
        r = _login(vol_user).post(url, {})
        assert r.status_code == 403


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER CREATE / UPDATE (app-based CRUD)
# ─────────────────────────────────────────────────────────────────────────────


def _volunteer_form_payload(unit, *, serial_no="S1", name="New Recruit", **extra):
    """
    Minimum POST body for VolunteerForm.

    Extra kwargs override or add fields (dob, aadhar_no, mobile, …).
    """
    payload = {
        "unit": str(unit.pk),
        "serial_no": serial_no,
        "name": name,
        "gender": "M",
        "category": "GEN",
        "blood_group": "UNK",
    }
    payload.update(extra)
    return payload


class TestVolunteerCreateView:
    url = reverse("personnel:volunteer-create")

    def test_unauthenticated_redirects_to_login(self):
        """Anonymous visitors cannot open the add-volunteer form."""
        r = Client().get(self.url)
        assert r.status_code == 302
        assert "login" in r["Location"]

    def test_volunteer_role_gets_403(self):
        """Volunteer-role logins have no roster-management rights."""
        unit = UnitFactory.create()
        vol_user = User.objects.create(
            username="vol_only_create",
            role=UserRole.VOLUNTEER,
            unit=unit,
        )
        vol_user.set_password("testpass123")
        vol_user.save()
        r = _login(vol_user).get(self.url)
        assert r.status_code == 403

    def test_uic_without_unit_gets_403(self):
        """A UIC account with no assigned unit cannot create volunteers."""
        uic = UICUserFactory.create(unit=None)
        r = _login(uic).get(self.url)
        assert r.status_code == 403

    def test_uic_get_shows_only_own_unit(self):
        """UIC create form unit dropdown is pinned to their assigned unit."""
        unit = UnitFactory.create()
        UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        r = _login(uic).get(self.url)
        assert r.status_code == 200
        form = r.context["form"]
        assert list(form.fields["unit"].queryset) == [unit]
        assert "Add Volunteer" in r.content.decode()

    def test_uic_creates_volunteer_in_own_unit(self):
        """Happy path: UIC POST creates an active volunteer on their unit."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        r = _login(uic).post(self.url, _volunteer_form_payload(unit, name="Amit Roy"))
        assert r.status_code == 302
        vol = Volunteer.objects.get(name="Amit Roy")
        assert vol.unit_id == unit.pk
        assert vol.is_active is True
        assert r["Location"].endswith(
            reverse("personnel:volunteer-detail", kwargs={"pk": vol.pk}),
        )

    def test_uic_cannot_create_for_another_unit(self):
        """Forged unit PK must not create a volunteer on a foreign district."""
        own = UnitFactory.create()
        other = UnitFactory.create()
        uic = UICUserFactory.create(unit=own)
        r = _login(uic).post(
            self.url,
            _volunteer_form_payload(other, name="Should Not Exist"),
        )
        assert r.status_code == 200
        assert Volunteer.objects.filter(name="Should Not Exist").count() == 0

    def test_admin_creates_volunteer_on_any_unit(self):
        """Admin may post a new volunteer to any district."""
        admin = AdminUserFactory.create()
        unit = UnitFactory.create()
        r = _login(admin).post(
            self.url,
            _volunteer_form_payload(unit, name="HQ Recruit"),
        )
        assert r.status_code == 302
        vol = Volunteer.objects.get(name="HQ Recruit")
        assert vol.unit_id == unit.pk

    def test_duplicate_serial_no_in_unit_is_rejected(self):
        """Composite unique (unit, serial_no) must surface as a form error."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        VolunteerFactory.create(unit=unit, serial_no="DUP1", name="Existing")
        r = _login(uic).post(
            self.url,
            _volunteer_form_payload(unit, serial_no="DUP1", name="Clone"),
        )
        assert r.status_code == 200
        assert Volunteer.objects.filter(name="Clone").count() == 0
        form = r.context["form"]
        assert form.errors

    def test_aadhaar_spaces_are_normalised_and_date_60_filled(self):
        """Spaced Aadhaar compresses; blank date_60 is derived from DOB + 60."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        r = _login(uic).post(
            self.url,
            _volunteer_form_payload(
                unit,
                name="Dated Volunteer",
                aadhar_no="4522 1011 5273",
                dob="1966-03-15",
            ),
        )
        assert r.status_code == 302
        vol = Volunteer.objects.get(name="Dated Volunteer")
        assert vol.aadhar_no == "452210115273"
        assert vol.dob == date(1966, 3, 15)
        assert vol.date_60 == date(2026, 3, 15)

    def test_invalid_aadhar_is_rejected(self):
        """Non-12-digit Aadhaar must fail with the model regex validator message."""
        from civil_defence_app.personnel.models import AADHAAR_VALIDATOR

        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        r = _login(uic).post(
            self.url,
            _volunteer_form_payload(unit, name="Bad Aadhaar", aadhar_no="12345"),
        )
        assert r.status_code == 200
        assert Volunteer.objects.filter(name="Bad Aadhaar").count() == 0
        form = r.context["form"]
        assert "aadhar_no" in form.errors
        assert str(AADHAAR_VALIDATOR.message) in str(form.errors["aadhar_no"])

    def test_list_shows_add_button_for_uic(self):
        """UIC volunteer list includes the app-based create affordance."""
        uic = UICUserFactory.create()
        r = _login(uic).get(reverse("personnel:volunteer-list"))
        assert r.status_code == 200
        assert reverse("personnel:volunteer-create") in r.content.decode()

    def test_list_hides_add_button_for_volunteer_role(self):
        """Volunteer-role users can browse the list but must not see Add."""
        unit = UnitFactory.create()
        vol_user = User.objects.create(
            username="vol_only_list",
            role=UserRole.VOLUNTEER,
            unit=unit,
        )
        vol_user.set_password("testpass123")
        vol_user.save()
        r = _login(vol_user).get(reverse("personnel:volunteer-list"))
        assert r.status_code == 200
        assert reverse("personnel:volunteer-create") not in r.content.decode()


class TestVolunteerUpdateView:
    def test_uic_updates_own_unit_volunteer(self):
        """UIC can change roster fields for a volunteer in their unit."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit, name="Old Name", serial_no="U1")
        url = reverse("personnel:volunteer-update", kwargs={"pk": vol.pk})
        r = _login(uic).post(
            url,
            _volunteer_form_payload(unit, serial_no="U1", name="New Name", mobile="999"),
        )
        assert r.status_code == 302
        vol.refresh_from_db()
        assert vol.name == "New Name"
        assert vol.mobile == "999"

    def test_uic_other_unit_returns_404(self):
        """UIC must not open the edit form for a foreign-unit volunteer."""
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit_a)
        vol = VolunteerFactory.create(unit=unit_b, name="Foreign")
        url = reverse("personnel:volunteer-update", kwargs={"pk": vol.pk})
        r = _login(uic).get(url)
        assert r.status_code == 404

    def test_admin_can_edit_any_unit(self):
        """Admin update form is available for volunteers in every district."""
        admin = AdminUserFactory.create()
        vol = VolunteerFactory.create(name="Anywhere")
        url = reverse("personnel:volunteer-update", kwargs={"pk": vol.pk})
        r = _login(admin).get(url)
        assert r.status_code == 200
        assert "Edit Volunteer" in r.content.decode()

    def test_detail_shows_edit_for_owning_uic(self):
        """Volunteer detail Edit button is visible to the unit's UIC."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit)
        r = _login(uic).get(
            reverse("personnel:volunteer-detail", kwargs={"pk": vol.pk}),
        )
        assert r.status_code == 200
        html = r.content.decode()
        assert reverse("personnel:volunteer-update", kwargs={"pk": vol.pk}) in html

    def test_volunteer_role_gets_403_on_update(self):
        """Volunteer-role logins cannot edit roster rows."""
        unit = UnitFactory.create()
        vol_user = User.objects.create(
            username="vol_only_update",
            role=UserRole.VOLUNTEER,
            unit=unit,
        )
        vol_user.set_password("testpass123")
        vol_user.save()
        vol = VolunteerFactory.create(unit=unit)
        url = reverse("personnel:volunteer-update", kwargs={"pk": vol.pk})
        r = _login(vol_user).get(url)
        assert r.status_code == 403


# ─────────────────────────────────────────────────────────────────────────────
# OFFICE DUTY — MONTHLY CSV
# ─────────────────────────────────────────────────────────────────────────────


def _csv_bytes_for_volunteers(
    *vols: Volunteer,
    days: str = "3",
    nature: str | None = None,
    include_nature_column: bool = True,
) -> bytes:
    """
    Build a filled monthly-duty CSV for the given volunteers.

    When ``include_nature_column`` is False, omit nature_of_duty so older
    CSV uploads (defaulting to Office) remain covered by tests.
    """
    buf = StringIO()
    w = csv.writer(buf)
    if include_nature_column:
        w.writerow(
            [
                "serial_no",
                "name",
                "volunteer_id",
                "unit",
                "days_worked",
                "nature_of_duty",
            ],
        )
        for vol in vols:
            w.writerow(
                [
                    vol.serial_no or "",
                    vol.name or "",
                    str(vol.pk),
                    vol.unit.name if vol.unit_id else "",
                    days,
                    nature if nature is not None else "",
                ],
            )
    else:
        w.writerow(["serial_no", "name", "volunteer_id", "days_worked"])
        for vol in vols:
            w.writerow([vol.serial_no or "", vol.name or "", str(vol.pk), days])
    return buf.getvalue().encode("utf-8")


def _csv_bytes_with_rows(
    rows: list[list[str]],
    *,
    include_nature_column: bool = False,
) -> bytes:
    """Build CSV bytes with explicit rows for edge-case parser tests."""
    buf = StringIO()
    w = csv.writer(buf)
    if include_nature_column:
        w.writerow(
            [
                "serial_no",
                "name",
                "volunteer_id",
                "unit",
                "days_worked",
                "nature_of_duty",
            ],
        )
    else:
        w.writerow(["serial_no", "name", "volunteer_id", "days_worked"])
    for row in rows:
        w.writerow(row)
    return buf.getvalue().encode("utf-8")


class TestOfficeDutyMonthlyHubAndDownload:
    hub = reverse("personnel:office-duty-monthly")
    dl = reverse("personnel:office-duty-template-download")

    def test_hub_unauthenticated_redirects(self):
        assert Client().get(self.hub).status_code == 302

    def test_volunteer_role_gets_403_on_hub(self):
        unit = UnitFactory.create()
        vol_user = User.objects.create(
            username="vol_only", role=UserRole.VOLUNTEER, unit=unit
        )
        vol_user.set_password("testpass123")
        vol_user.save()
        r = _login(vol_user).get(self.hub)
        assert r.status_code == 403

    def test_admin_download_template_200(self):
        admin = AdminUserFactory.create()
        unit = UnitFactory.create()
        VolunteerFactory.create(unit=unit, serial_no="S1", name="A", is_active=True)
        q = f"dl-year=2026&dl-month=4&dl-unit={unit.pk}"
        r = _login(admin).get(f"{self.dl}?{q}")
        assert r.status_code == 200
        assert "text/csv" in r["Content-Type"]
        body = r.content.decode("utf-8-sig")
        assert "volunteer_id" in body
        assert "nature_of_duty" in body
        assert "S1" in body

    def test_uic_download_uses_own_unit(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        VolunteerFactory.create(unit=unit, is_active=True)
        q = "dl-year=2026&dl-month=3"
        r = _login(uic).get(f"{self.dl}?{q}")
        assert r.status_code == 200

    def test_parent_uic_download_includes_child_volunteers(self):
        """
        HQ Unit In-Charge CSV includes personnel from HQ and every child unit.

        Subunit UICs still download only their own unit's rows.
        """
        hq = UnitFactory.create(name="OD HQ")
        csa = UnitFactory.create(name="OD CSA", parent=hq)
        nsa = UnitFactory.create(name="OD NSA", parent=hq)
        hq_vol = VolunteerFactory.create(
            unit=hq, serial_no="H1", name="HQ Person", is_active=True
        )
        csa_vol = VolunteerFactory.create(
            unit=csa, serial_no="C1", name="CSA Person", is_active=True
        )
        nsa_vol = VolunteerFactory.create(
            unit=nsa, serial_no="N1", name="NSA Person", is_active=True
        )
        hq_uic = UICUserFactory.create(unit=hq)
        csa_uic = UICUserFactory.create(unit=csa)

        hq_body = (
            _login(hq_uic)
            .get(f"{self.dl}?dl-year=2026&dl-month=5")
            .content.decode("utf-8-sig")
        )
        assert "unit" in hq_body.splitlines()[0]
        assert str(hq_vol.pk) in hq_body
        assert str(csa_vol.pk) in hq_body
        assert str(nsa_vol.pk) in hq_body
        assert "OD CSA" in hq_body

        csa_body = (
            _login(csa_uic)
            .get(f"{self.dl}?dl-year=2026&dl-month=5")
            .content.decode("utf-8-sig")
        )
        assert str(csa_vol.pk) in csa_body
        assert str(hq_vol.pk) not in csa_body
        assert str(nsa_vol.pk) not in csa_body


class TestOfficeDutyMonthlyUpload:
    upload_url = reverse("personnel:office-duty-upload")

    def test_admin_upload_creates_rows_and_submission(self):
        admin = AdminUserFactory.create()
        unit = UnitFactory.create()
        vol = VolunteerFactory.create(
            unit=unit, serial_no="X1", name="Tester", is_active=True
        )
        csv_bytes = _csv_bytes_for_volunteers(vol, days="5")
        f = SimpleUploadedFile("filled.csv", csv_bytes, content_type="text/csv")
        client = _login(admin)
        r = client.post(
            self.upload_url,
            {
                "up-year": "2026",
                "up-month": "6",
                "up-unit": str(unit.pk),
                "up-csv_file": f,
            },
        )
        assert r.status_code == 302
        row = VolunteerOfficeDutyMonth.objects.get(volunteer=vol, year=2026, month=6)
        assert row.days_worked == 5
        # Blank nature_of_duty defaults to Office (O).
        assert row.nature_of_duty == "O"
        # Wage accountability: the Admin who uploaded the CSV is stored as the assigner.
        assert row.recorded_by == admin
        submission = OfficeDutyMonthSubmission.objects.get(
            unit=unit,
            year=2026,
            month=6,
        )
        assert submission.submitted_by == admin

    def test_upload_qrt_nature_and_legacy_csv_defaults_to_office(self):
        """
        Nature Q stores QRT; older CSVs without the column default to Office.
        Invalid nature is rejected. Re-upload can flip nature on the same month.
        """
        from civil_defence_app.personnel.models import DutyNature
        from civil_defence_app.personnel.office_duty_csv import apply_office_duty_csv_upload

        admin = AdminUserFactory.create()
        unit = UnitFactory.create()
        vol = VolunteerFactory.create(unit=unit, serial_no="N1", name="Nat", is_active=True)

        # Legacy CSV (no nature column) → Office.
        count = apply_office_duty_csv_upload(
            _csv_bytes_for_volunteers(vol, days="7", include_nature_column=False),
            unit,
            2026,
            1,
            admin,
        )
        assert count == 1
        row = VolunteerOfficeDutyMonth.objects.get(volunteer=vol, year=2026, month=1)
        assert row.nature_of_duty == DutyNature.OFFICE
        assert row.days_worked == 7

        # Explicit Q → QRT.
        apply_office_duty_csv_upload(
            _csv_bytes_for_volunteers(vol, days="10", nature="Q"),
            unit,
            2026,
            1,
            admin,
        )
        row.refresh_from_db()
        assert row.nature_of_duty == DutyNature.QRT
        assert row.days_worked == 10

        # Invalid nature rejected.
        from django.core.exceptions import ValidationError

        with pytest.raises(ValidationError, match="nature_of_duty"):
            apply_office_duty_csv_upload(
                _csv_bytes_for_volunteers(vol, days="3", nature="X"),
                unit,
                2026,
                2,
                admin,
            )

    def test_uic_upload_records_uic_as_assigned_by(self):
        """
        Unit In-Charge CSV uploads must attribute each office-duty month to that UIC,
        mirroring IncidentAssignment.assigned_by for operational duties.
        """
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit, name="District UIC")
        vol = VolunteerFactory.create(
            unit=unit,
            serial_no="U1",
            name="Office Worker",
            is_active=True,
        )
        csv_bytes = _csv_bytes_for_volunteers(vol, days="8")
        f = SimpleUploadedFile("uic.csv", csv_bytes, content_type="text/csv")
        # UIC forms hide the unit field and inject user.unit in clean(); do not
        # post a unit PK against the empty ModelChoice queryset.
        r = _login(uic).post(
            self.upload_url,
            {
                "up-year": "2026",
                "up-month": "3",
                "up-csv_file": f,
            },
        )
        assert r.status_code == 302
        row = VolunteerOfficeDutyMonth.objects.get(volunteer=vol, year=2026, month=3)
        assert row.recorded_by == uic
        assert row.days_worked == 8

    def test_parent_uic_upload_accepts_child_volunteers_and_marks_all_units(self):
        """
        Combined HQ upload may reference child-unit volunteer_ids and marks
        submission rows for HQ plus every child unit in the managed tree.
        """
        hq = UnitFactory.create(name="Upload HQ")
        csa = UnitFactory.create(name="Upload CSA", parent=hq)
        nsa = UnitFactory.create(name="Upload NSA", parent=hq)
        hq_uic = UICUserFactory.create(unit=hq)
        hq_vol = VolunteerFactory.create(unit=hq, serial_no="H9", name="HQ Vol")
        csa_vol = VolunteerFactory.create(unit=csa, serial_no="C9", name="CSA Vol")
        csv_bytes = _csv_bytes_for_volunteers(hq_vol, csa_vol, days="4")
        f = SimpleUploadedFile("hq.csv", csv_bytes, content_type="text/csv")
        r = _login(hq_uic).post(
            self.upload_url,
            {
                "up-year": "2026",
                "up-month": "7",
                "up-csv_file": f,
            },
        )
        assert r.status_code == 302
        assert VolunteerOfficeDutyMonth.objects.get(
            volunteer=csa_vol, year=2026, month=7
        ).days_worked == 4
        submitted_units = set(
            OfficeDutyMonthSubmission.objects.filter(
                year=2026, month=7
            ).values_list("unit_id", flat=True)
        )
        assert submitted_units == {hq.pk, csa.pk, nsa.pk}

    def test_uic_cannot_assign_office_duty_for_another_unit(self):
        """
        Even if a UIC posts another unit's primary key, the form must pin the
        upload to their own unit and reject foreign volunteers from the CSV.
        """
        unit_own = UnitFactory.create()
        unit_other = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit_own)
        foreign_vol = VolunteerFactory.create(
            unit=unit_other,
            serial_no="FX1",
            name="Other Unit Volunteer",
            is_active=True,
        )
        csv_bytes = _csv_bytes_for_volunteers(foreign_vol, days="4")
        f = SimpleUploadedFile("cross.csv", csv_bytes, content_type="text/csv")
        r = _login(uic).post(
            self.upload_url,
            {
                "up-year": "2026",
                "up-month": "4",
                "up-unit": str(unit_other.pk),
                "up-csv_file": f,
            },
        )
        assert r.status_code == 302
        assert VolunteerOfficeDutyMonth.objects.count() == 0
        assert not OfficeDutyMonthSubmission.objects.filter(
            unit=unit_other,
            year=2026,
            month=4,
        ).exists()

    def test_upload_rejects_wrong_unit_volunteer(self):
        admin = AdminUserFactory.create()
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        vol_b = VolunteerFactory.create(unit=unit_b, serial_no="B1", is_active=True)
        csv_bytes = _csv_bytes_for_volunteers(vol_b)
        f = SimpleUploadedFile("bad.csv", csv_bytes, content_type="text/csv")
        client = _login(admin)
        r = client.post(
            self.upload_url,
            {
                "up-year": "2026",
                "up-month": "5",
                "up-unit": str(unit_a.pk),
                "up-csv_file": f,
            },
        )
        assert r.status_code == 302
        assert VolunteerOfficeDutyMonth.objects.count() == 0

    def test_upload_same_csv_twice_updates_existing_without_duplicates(self):
        admin = AdminUserFactory.create()
        unit = UnitFactory.create()
        vol = VolunteerFactory.create(
            unit=unit,
            serial_no="R1",
            name="Retry Safe",
            is_active=True,
        )
        csv_bytes = _csv_bytes_for_volunteers(vol, days="6")
        client = _login(admin)

        first = client.post(
            self.upload_url,
            {
                "up-year": "2026",
                "up-month": "7",
                "up-unit": str(unit.pk),
                "up-csv_file": SimpleUploadedFile(
                    "filled.csv",
                    csv_bytes,
                    content_type="text/csv",
                ),
            },
        )
        second = client.post(
            self.upload_url,
            {
                "up-year": "2026",
                "up-month": "7",
                "up-unit": str(unit.pk),
                "up-csv_file": SimpleUploadedFile(
                    "filled-again.csv",
                    csv_bytes,
                    content_type="text/csv",
                ),
            },
        )

        assert first.status_code == 302
        assert second.status_code == 302
        rows = VolunteerOfficeDutyMonth.objects.filter(
            volunteer=vol,
            year=2026,
            month=7,
        )
        assert rows.count() == 1
        assert rows.first().days_worked == 6

    def test_upload_appended_row_creates_new_volunteer(self):
        admin = AdminUserFactory.create()
        unit = UnitFactory.create()
        existing = VolunteerFactory.create(
            unit=unit,
            serial_no="S9",
            name="Existing Person",
            is_active=True,
        )
        csv_bytes = _csv_bytes_with_rows(
            [
                [existing.serial_no, existing.name, str(existing.pk), "4"],
                ["", "New Recruit", "", "7"],
            ],
        )
        f = SimpleUploadedFile("filled.csv", csv_bytes, content_type="text/csv")
        client = _login(admin)
        r = client.post(
            self.upload_url,
            {
                "up-year": "2026",
                "up-month": "6",
                "up-unit": str(unit.pk),
                "up-csv_file": f,
            },
        )
        assert r.status_code == 302
        new_vol = Volunteer.objects.get(unit=unit, name="New Recruit")
        assert new_vol.serial_no == "S10"
        assert new_vol.is_active is True
        assert VolunteerOfficeDutyMonth.objects.get(
            volunteer=new_vol,
            year=2026,
            month=6,
        ).days_worked == 7


class TestOfficeDutyStatusAndEmail:
    status_url = reverse("personnel:office-duty-status")
    email_url = reverse("personnel:office-duty-email-uic")

    def test_uic_gets_403_on_status(self):
        uic = UICUserFactory.create()
        r = _login(uic).get(self.status_url)
        assert r.status_code == 403

    def test_admin_status_shows_submitted_flag(self):
        admin = AdminUserFactory.create()
        unit = UnitFactory.create()
        OfficeDutyMonthSubmission.objects.create(
            unit=unit, year=2026, month=8, submitted_by=admin
        )
        r = _login(admin).get(self.status_url, {"st-year": "2026", "st-month": "8"})
        assert r.status_code == 200
        html = r.content.decode()
        assert unit.name in html
        assert "Submitted" in html

    def test_email_uic_sends_attachment_when_email_present(self):
        mail.outbox.clear()
        admin = AdminUserFactory.create()
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit, email="uic@example.test")
        r = _login(admin).post(
            self.email_url,
            {
                "em-unit": str(unit.pk),
                "em-year": "2026",
                "em-month": "9",
            },
        )
        assert r.status_code == 302
        assert len(mail.outbox) == 1
        msg = mail.outbox[0]
        assert msg.to == ["uic@example.test"]
        assert len(msg.attachments) == 1
        assert msg.attachments[0][2] == "text/csv"

    def test_email_no_outbox_when_uic_has_no_email(self):
        mail.outbox.clear()
        admin = AdminUserFactory.create()
        unit = UnitFactory.create()
        UICUserFactory.create(unit=unit, email="")
        r = _login(admin).post(
            self.email_url,
            {
                "em-unit": str(unit.pk),
                "em-year": "2026",
                "em-month": "10",
            },
        )
        assert r.status_code == 302
        assert len(mail.outbox) == 0
