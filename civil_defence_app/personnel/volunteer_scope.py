"""
Shared volunteer selection scoping for Incident, Training, Bandobust, etc.

Rules (application ``role``, not Django ``is_staff``):
  - Admin (``is_admin_role`` or ``is_superuser``): every active volunteer in the
    State — HQ seeding on a UIC's behalf, multi-unit deployments, HQ training.
  - Unit In-Charge: active volunteers in their unit plus descendants
    (``Unit.managed_unit_ids()``).
"""

from __future__ import annotations

from django.db.models import QuerySet

from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.models import Volunteer


def is_volunteer_selection_admin(user) -> bool:
    """
    Return whether ``user`` may pick any active volunteer statewide.

    Matches Training's historical ``_is_admin`` check so superusers keep the
    same HQ-operator access as application ADMIN role holders.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    return bool(
        getattr(user, "is_superuser", False)
        or getattr(user, "is_admin_role", False),
    )


def can_search_volunteers_for_selection(user) -> bool:
    """
    Return whether ``user`` may call the volunteer autocomplete search API.

    Admins/superusers always may. UICs need an assigned unit so the managed
    tree has a root.
    """
    if is_volunteer_selection_admin(user):
        return True
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_unit_in_charge", False)
        and getattr(user, "unit_id", None) is not None,
    )


def active_volunteers_queryset(
    user,
    *,
    unit: Unit | None = None,
) -> QuerySet[Volunteer]:
    """
    Active volunteers the ``user`` may select in forms / autocomplete.

    Parameters
    ----------
    user :
        Requesting user. Admin → statewide; UIC → managed tree.
    unit :
        Optional root for UIC (or Admin when a form pins a tree). When omitted
        for a UIC, ``user.unit`` is used. Admin ignores ``unit`` and returns
        every active volunteer. Missing unit for a non-admin yields an empty
        queryset so forms cannot leak PKs.
    """
    base = (
        Volunteer.objects.filter(is_active=True)
        .select_related("unit")
        .order_by("unit__name", "name")
    )

    if is_volunteer_selection_admin(user):
        return base

    scope_unit = unit
    if scope_unit is None:
        scope_unit = getattr(user, "unit", None)
    if scope_unit is None:
        return Volunteer.objects.none()

    return base.filter(unit_id__in=scope_unit.managed_unit_ids())


def volunteer_scope_shows_unit(user, *, unit: Unit | None = None) -> bool:
    """
    Whether autocomplete labels should include the unit name.

    Always true for Admin (statewide). For UIC, true when the managed tree
    contains more than one unit (parent HQ).
    """
    if is_volunteer_selection_admin(user):
        return True
    scope_unit = unit or getattr(user, "unit", None)
    if scope_unit is None:
        return False
    return len(scope_unit.managed_unit_ids()) > 1


def volunteer_autocomplete_label(vol: Volunteer, *, show_unit: bool) -> str:
    """
    Build a human label for autocomplete chips / dropdown rows.

    When ``show_unit`` is True and the volunteer has a unit, append
    `` (UnitName)`` so HQ operators can tell same-named people apart.
    """
    # Volunteer.name is the display name used everywhere else in the UI.
    if show_unit and vol.unit_id is not None:
        return f"{vol.name} ({vol.unit.name})"
    return vol.name


def search_active_volunteers(
    user,
    query: str,
    *,
    unit: Unit | None = None,
    limit: int = 40,
) -> list[dict[str, str | int]]:
    """
    Name-substring search over the scoped active volunteer pool.

    Returns plain dicts ``{"id": pk, "label": "..."}`` for jQuery UI
    autocomplete JSON responses. Empty ``query`` yields an empty list.
    """
    # Strip so accidental whitespace does not return the whole pool.
    q = (query or "").strip()
    if len(q) < 1:
        return []

    qs = active_volunteers_queryset(user, unit=unit).filter(name__icontains=q)[:limit]
    show_unit = volunteer_scope_shows_unit(user, unit=unit)
    return [
        {
            "id": vol.pk,
            "label": volunteer_autocomplete_label(vol, show_unit=show_unit),
        }
        for vol in qs
    ]
