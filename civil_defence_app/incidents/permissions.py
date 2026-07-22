"""Object-level authorization rules for incidents and their diary entries.

Keeping these decisions in one module prevents a template, view, or future API
from accidentally applying a different interpretation of the same role rule.
Every public helper returns a boolean and performs no database writes.
"""

from civil_defence_app.users.models import UserRole

from .models import Incident
from .models import IncidentLog
from .models import IncidentStatus


# Role checks deliberately use the application's ``role`` field. Django's
# ``is_staff`` and ``is_superuser`` flags control access to Django facilities;
# they do not grant operational incident permissions in this application.
def is_incident_admin(user) -> bool:
    """Return whether an authenticated user has the application ADMIN role."""
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "role", None) == UserRole.ADMIN,
    )


def is_unit_in_charge_for(user, incident: Incident) -> bool:
    """Return whether a Unit In-Charge owns the incident through their unit."""
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "role", None) == UserRole.UNIT_IN_CHARGE
        and getattr(user, "unit_id", None) is not None
        and user.unit_id == incident.unit_id,
    )


# Creation has no Incident object yet, so the target Unit is the authorization
# object. Admins may create for any selected unit; a Unit In-Charge may create
# only for the unit assigned to their account.
def can_create_incident(user, unit) -> bool:
    """Return whether the user may create an incident for ``unit``."""
    if not getattr(user, "is_authenticated", False) or unit is None:
        return False
    if is_incident_admin(user):
        return True
    return bool(
        getattr(user, "role", None) == UserRole.UNIT_IN_CHARGE
        and getattr(user, "unit_id", None) == unit.pk,
    )


def can_view_incident(user, incident: Incident) -> bool:
    """Return whether the user may view an incident."""
    return bool(getattr(user, "is_authenticated", False) and incident is not None)


# Closed incidents are historical records for Unit In-Charge users. Admins
# remain able to correct or remove them, while Volunteers and other roles are
# read-only regardless of unit.
def can_change_incident(user, incident: Incident) -> bool:
    """Return whether the user may edit, report on, or attach media to an incident."""
    if is_incident_admin(user):
        return True
    return bool(
        incident.status != IncidentStatus.CLOSED
        and is_unit_in_charge_for(user, incident),
    )


def can_delete_incident(user, incident: Incident) -> bool:
    """Return whether the user may delete an incident."""
    return can_change_incident(user, incident)


# A diary entry inherits ownership and lifecycle state from its parent
# Incident. Adding receives the parent object; viewing/changing/deleting
# receives the concrete IncidentLog object.
def can_create_incident_log(user, incident: Incident) -> bool:
    """Return whether the user may add a diary entry to an incident."""
    return can_change_incident(user, incident)


def can_view_incident_log(user, entry: IncidentLog) -> bool:
    """Return whether the user may view a diary entry."""
    return can_view_incident(user, entry.incident)


def can_change_incident_log(user, entry: IncidentLog) -> bool:
    """Return whether the user may edit a diary entry."""
    return can_change_incident(user, entry.incident)


def can_delete_incident_log(user, entry: IncidentLog) -> bool:
    """Return whether the user may delete a diary entry."""
    return can_delete_incident(user, entry.incident)
