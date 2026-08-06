"""
Shared equipment / vehicle selection scoping for Incident and Bandobust.

Same Admin vs UIC rule as volunteers (see ``volunteer_scope``):
  - Admin / superuser: every functional / available item in the State.
  - Unit In-Charge: items in their unit plus descendants (``managed_unit_ids``).
"""

from __future__ import annotations

from django.db.models import QuerySet

from civil_defence_app.equipment.models import Equipment
from civil_defence_app.fleet.models import Vehicle
from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin


def functional_equipment_queryset(
    *,
    statewide: bool,
    unit: Unit | None = None,
) -> QuerySet[Equipment]:
    """
    Functional (``status="OK"``) equipment allowed for form pick-lists.

    ``statewide`` True (Admin) → every OK item. Otherwise require ``unit`` and
    filter to that unit's managed tree. No unit and not statewide → empty.
    """
    # Base pool: only gear that can be deployed (not under repair / disposed).
    base = Equipment.objects.filter(status="OK").select_related("unit").order_by(
        "unit__name",
        "category",
        "name",
    )
    if statewide:
        return base
    if unit is None:
        return Equipment.objects.none()
    return base.filter(unit_id__in=unit.managed_unit_ids())


def available_vehicles_queryset(
    *,
    statewide: bool,
    unit: Unit | None = None,
) -> QuerySet[Vehicle]:
    """
    Available vehicles allowed for form pick-lists.

    ``statewide`` True (Admin) → every AVAILABLE vehicle. Otherwise require
    ``unit`` and filter to that unit's managed tree.
    """
    # Only vehicles free for dispatch (not already deployed / in maintenance).
    base = (
        Vehicle.objects.filter(status="AVAILABLE")
        .select_related("unit")
        .order_by("unit__name", "vehicle_type", "registration_no")
    )
    if statewide:
        return base
    if unit is None:
        return Vehicle.objects.none()
    return base.filter(unit_id__in=unit.managed_unit_ids())


def resources_for_user(
    user,
    *,
    unit: Unit | None = None,
) -> tuple[QuerySet[Equipment], QuerySet[Vehicle]]:
    """
    Convenience: equipment + vehicle pools for ``user`` (Admin statewide / UIC tree).

    Uses the same admin check as volunteer selection so HQ operators stay consistent.
    """
    statewide = is_volunteer_selection_admin(user)
    scope_unit = unit
    if not statewide and scope_unit is None:
        scope_unit = getattr(user, "unit", None)
    return (
        functional_equipment_queryset(statewide=statewide, unit=scope_unit),
        available_vehicles_queryset(statewide=statewide, unit=scope_unit),
    )
