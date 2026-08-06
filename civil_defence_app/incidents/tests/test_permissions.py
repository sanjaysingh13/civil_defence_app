"""Authorization matrix tests for incidents and incident diary entries."""

import pytest
from django.contrib.auth.models import AnonymousUser

from civil_defence_app.incidents.models import IncidentAssignment
from civil_defence_app.incidents.models import IncidentLog
from civil_defence_app.incidents.models import IncidentStatus
from civil_defence_app.incidents.permissions import can_change_incident
from civil_defence_app.incidents.permissions import can_change_incident_log
from civil_defence_app.incidents.permissions import can_create_incident
from civil_defence_app.incidents.permissions import can_create_incident_log
from civil_defence_app.incidents.permissions import can_delete_incident
from civil_defence_app.incidents.permissions import can_delete_incident_assignment
from civil_defence_app.incidents.permissions import can_delete_incident_log
from civil_defence_app.incidents.permissions import can_view_incident
from civil_defence_app.incidents.permissions import can_view_incident_log
from civil_defence_app.users.models import UserRole

from .factories import AdminUserFactory
from .factories import IncidentFactory
from .factories import UICUserFactory
from .factories import UnitFactory
from .factories import VolunteerFactory

pytestmark = pytest.mark.django_db


# This fixture creates a real diary row because log-entry helpers authorize
# through ``entry.incident``. Using a persisted relation also verifies the same
# object shape that Django views and templates will receive.
@pytest.fixture
def open_incident_and_entry():
    incident = IncidentFactory.create(status=IncidentStatus.OPEN)
    entry = IncidentLog.objects.create(
        incident=incident,
        timestamp=incident.created_at,
        action_taken="Response team dispatched.",
    )
    return incident, entry


def test_any_authenticated_role_can_view_every_incident_and_entry(
    open_incident_and_entry,
):
    incident, entry = open_incident_and_entry
    viewer = UICUserFactory.create(role=UserRole.VOLUNTEER)

    assert can_view_incident(viewer, incident) is True
    assert can_view_incident_log(viewer, entry) is True
    assert can_view_incident(AnonymousUser(), incident) is False
    assert can_view_incident_log(AnonymousUser(), entry) is False


def test_admin_role_has_unrestricted_crud_including_closed_incidents():
    admin = AdminUserFactory.create()
    other_unit = UnitFactory.create()
    incident = IncidentFactory.create(
        unit=other_unit,
        status=IncidentStatus.CLOSED,
    )
    entry = IncidentLog.objects.create(
        incident=incident,
        timestamp=incident.created_at,
        action_taken="Incident closed.",
    )

    assert can_create_incident(admin, other_unit) is True
    assert can_change_incident(admin, incident) is True
    assert can_delete_incident(admin, incident) is True
    assert can_create_incident_log(admin, incident) is True
    assert can_change_incident_log(admin, entry) is True
    assert can_delete_incident_log(admin, entry) is True


def test_owning_uic_can_mutate_own_incidents_including_closed():
    uic = UICUserFactory.create()
    own_open = IncidentFactory.create(unit=uic.unit, status=IncidentStatus.OPEN)
    own_closed = IncidentFactory.create(
        unit=uic.unit,
        status=IncidentStatus.CLOSED,
    )
    other_incident = IncidentFactory.create(status=IncidentStatus.OPEN)
    own_entry = IncidentLog.objects.create(
        incident=own_open,
        timestamp=own_open.created_at,
        action_taken="Own unit action.",
    )
    other_entry = IncidentLog.objects.create(
        incident=other_incident,
        timestamp=other_incident.created_at,
        action_taken="Other unit action.",
    )

    assert can_create_incident(uic, uic.unit) is True
    assert can_create_incident(uic, other_incident.unit) is False
    assert can_change_incident(uic, own_open) is True
    assert can_delete_incident(uic, own_open) is True
    assert can_change_incident(uic, own_closed) is True
    assert can_delete_incident(uic, own_closed) is True
    assert can_change_incident(uic, other_incident) is False
    assert can_create_incident_log(uic, own_open) is True
    assert can_change_incident_log(uic, own_entry) is True
    assert can_change_incident_log(uic, other_entry) is False


def test_volunteer_and_superuser_without_admin_role_are_read_only(
    open_incident_and_entry,
):
    incident, entry = open_incident_and_entry
    volunteer = UICUserFactory.create(
        role=UserRole.VOLUNTEER,
        is_superuser=True,
    )

    assert can_create_incident(volunteer, incident.unit) is False
    assert can_change_incident(volunteer, incident) is False
    assert can_delete_incident(volunteer, incident) is False
    assert can_create_incident_log(volunteer, incident) is False
    assert can_change_incident_log(volunteer, entry) is False
    assert can_delete_incident_log(volunteer, entry) is False


# Assignment removal: Admin (any incident), owning UIC (own unit), or superuser.
def test_admin_owning_uic_and_superuser_can_delete_incident_assignment():
    uic = UICUserFactory.create()
    other_uic = UICUserFactory.create()
    incident = IncidentFactory.create(unit=uic.unit)
    volunteer = VolunteerFactory.create(unit=uic.unit)
    assignment = IncidentAssignment.objects.create(
        incident=incident,
        volunteer=volunteer,
        assigned_by=uic,
    )
    admin = AdminUserFactory.create(is_superuser=False)
    django_superuser = AdminUserFactory.create(is_superuser=True)

    assert can_delete_incident_assignment(uic, assignment) is True
    assert can_delete_incident_assignment(other_uic, assignment) is False
    assert can_delete_incident_assignment(admin, assignment) is True
    assert can_delete_incident_assignment(AnonymousUser(), assignment) is False
    assert can_delete_incident_assignment(django_superuser, assignment) is True
    assert can_delete_incident_assignment(django_superuser, None) is False
