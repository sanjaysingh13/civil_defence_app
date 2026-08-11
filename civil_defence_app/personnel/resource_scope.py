"""
Shared equipment / vehicle selection scoping for Incident and Bandobust.

Same Admin vs UIC rule as volunteers (see ``volunteer_scope``):
  - Admin / superuser: every functional / available item in the State.
  - Unit In-Charge: items in their unit plus descendants (``managed_unit_ids``).
"""

from __future__ import annotations

from django.db.models import Q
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
    base = (
        Equipment.objects.filter(status="OK")
        .select_related("unit", "equipment_type")
        .order_by(
            "unit__name",
            "category",
            "name",
        )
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


def _resource_label(obj, *, show_unit: bool) -> str:
    """
    Human label for autocomplete rows.

    Prefer the model's ``__str__`` (already includes unit for Equipment / Vehicle).
    When ``show_unit`` is False and the string ends with `` — UnitName``, strip
    that suffix so leaf-UIC lists stay short.
    """
    label = str(obj)
    if show_unit:
        return label
    # Equipment / Vehicle ``__str__`` use "… — {unit.name}".
    sep = " — "
    if sep in label:
        return label.rsplit(sep, 1)[0]
    return label


def search_functional_equipment(
    user,
    query: str,
    *,
    unit: Unit | None = None,
    limit: int = 40,
) -> list[dict[str, str | int]]:
    """
    Name / unique-id search over the scoped functional equipment pool.

    Returns ``{"id", "label"}`` dicts for jQuery UI autocomplete.
    Cached ~60s via ``selection_cache`` (same pattern as volunteer search).
    """
    from civil_defence_app.personnel.selection_cache import get_or_set_autocomplete
    from civil_defence_app.personnel.volunteer_scope import (
        is_volunteer_selection_admin,
    )
    from civil_defence_app.personnel.volunteer_scope import volunteer_scope_shows_unit

    q = (query or "").strip()
    if len(q) < 1:
        return []

    statewide = is_volunteer_selection_admin(user)
    scope_unit = unit
    if not statewide and scope_unit is None:
        scope_unit = getattr(user, "unit", None)

    def _compute() -> list[dict[str, str | int]]:
        qs = functional_equipment_queryset(
            statewide=statewide,
            unit=scope_unit,
        ).filter(
            # Match asset tag, legacy name, or type name when linked.
            Q(name__icontains=q)
            | Q(unique_id__icontains=q)
            | Q(equipment_type__name__icontains=q),
        )[:limit]
        show_unit = volunteer_scope_shows_unit(user, unit=scope_unit)
        return [
            {"id": item.pk, "label": _resource_label(item, show_unit=show_unit)}
            for item in qs
        ]

    return get_or_set_autocomplete(
        "equipment",
        statewide=statewide,
        unit_pk=getattr(scope_unit, "pk", None),
        query=q,
        limit=limit,
        compute=_compute,
    )


def search_available_vehicles(
    user,
    query: str,
    *,
    unit: Unit | None = None,
    limit: int = 40,
) -> list[dict[str, str | int]]:
    """
    Registration / type search over the scoped available vehicle pool.

    Cached ~60s via ``selection_cache``.
    """
    from civil_defence_app.personnel.selection_cache import get_or_set_autocomplete
    from civil_defence_app.personnel.volunteer_scope import (
        is_volunteer_selection_admin,
    )
    from civil_defence_app.personnel.volunteer_scope import volunteer_scope_shows_unit

    q = (query or "").strip()
    if len(q) < 1:
        return []

    statewide = is_volunteer_selection_admin(user)
    scope_unit = unit
    if not statewide and scope_unit is None:
        scope_unit = getattr(user, "unit", None)

    def _compute() -> list[dict[str, str | int]]:
        qs = available_vehicles_queryset(
            statewide=statewide,
            unit=scope_unit,
        ).filter(
            Q(registration_no__icontains=q) | Q(vehicle_type__icontains=q),
        )[:limit]
        show_unit = volunteer_scope_shows_unit(user, unit=scope_unit)
        return [
            {"id": item.pk, "label": _resource_label(item, show_unit=show_unit)}
            for item in qs
        ]

    return get_or_set_autocomplete(
        "vehicles",
        statewide=statewide,
        unit_pk=getattr(scope_unit, "pk", None),
        query=q,
        limit=limit,
        compute=_compute,
    )
