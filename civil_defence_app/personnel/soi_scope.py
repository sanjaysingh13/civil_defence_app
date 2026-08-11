"""
Shared SOI selection scoping for Incident, Training, etc.

Rules match volunteer selection (application ``role``, not Django ``is_staff``):
  - Admin (``is_admin_role`` or ``is_superuser``): every active SOI statewide.
  - Unit In-Charge: active SOIs in their unit plus descendants
    (``Unit.managed_unit_ids()``). A UIC who is themselves an SOI may select
    their own roster row when it sits in that managed tree.
"""

from __future__ import annotations

from django.db.models import QuerySet

from civil_defence_app.personnel.models import Soi
from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.volunteer_scope import can_search_volunteers_for_selection
from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin
from civil_defence_app.personnel.volunteer_scope import volunteer_scope_shows_unit

# Re-export the shared Admin/UIC gate so callers can import from one place
# when wiring SOI autocomplete without pulling volunteer helpers separately.
can_search_sois_for_selection = can_search_volunteers_for_selection


def active_sois_queryset(
    user,
    *,
    unit: Unit | None = None,
) -> QuerySet[Soi]:
    """
    Active SOIs the ``user`` may select in forms / autocomplete.

    Parameters
    ----------
    user :
        Requesting user. Admin → statewide; UIC → managed tree.
    unit :
        Optional root for UIC (or Admin when a form pins a tree). When omitted
        for a UIC, ``user.unit`` is used. Admin ignores ``unit`` and returns
        every active SOI. Missing unit for a non-admin yields an empty
        queryset so forms cannot leak PKs.
    """
    # Start from active SOIs only — inactive staff stay out of dispatch /
    # training pickers the same way inactive volunteers do.
    base = (
        Soi.objects.filter(is_active=True)
        .select_related("unit")
        .order_by("unit__name", "name")
    )

    # Statewide operators see every active SOI regardless of unit tree.
    if is_volunteer_selection_admin(user):
        return base

    # UIC (and any other non-admin): pin to managed tree under scope_unit.
    scope_unit = unit
    if scope_unit is None:
        scope_unit = getattr(user, "unit", None)
    if scope_unit is None:
        return Soi.objects.none()

    return base.filter(unit_id__in=scope_unit.managed_unit_ids())


def soi_scope_shows_unit(user, *, unit: Unit | None = None) -> bool:
    """
    Whether autocomplete labels should include the unit name.

    Delegates to the volunteer helper so Admin/UIC label behaviour stays identical.
    """
    return volunteer_scope_shows_unit(user, unit=unit)


def soi_autocomplete_label(soi: Soi, *, show_unit: bool) -> str:
    """
    Build a human label for autocomplete chips / dropdown rows.

    When ``show_unit`` is True and the SOI has a unit, append `` (UnitName)``
    so HQ operators can tell same-named people apart.
    """
    if show_unit and soi.unit_id is not None:
        return f"{soi.name} ({soi.unit.name})"
    return soi.name


def search_active_sois(
    user,
    query: str,
    *,
    unit: Unit | None = None,
    limit: int = 40,
) -> list[dict[str, str | int]]:
    """
    Name-substring search over the scoped active SOI pool.

    Returns plain dicts ``{"id": pk, "label": "..."}`` for jQuery UI
    autocomplete JSON responses. Empty ``query`` yields an empty list.

    Results are cached ~60s (see ``selection_cache``) keyed by Admin/UIC scope
    and normalised query so repeated keystrokes hit Redis/LocMem.
    """
    from civil_defence_app.personnel.selection_cache import get_or_set_autocomplete

    # Strip so accidental whitespace does not return the whole pool.
    q = (query or "").strip()
    if len(q) < 1:
        return []

    statewide = is_volunteer_selection_admin(user)
    scope_unit = unit
    if not statewide and scope_unit is None:
        scope_unit = getattr(user, "unit", None)

    def _compute() -> list[dict[str, str | int]]:
        qs = active_sois_queryset(user, unit=scope_unit).filter(
            name__icontains=q,
        )[:limit]
        show_unit = soi_scope_shows_unit(user, unit=scope_unit)
        return [
            {
                "id": soi.pk,
                "label": soi_autocomplete_label(soi, show_unit=show_unit),
            }
            for soi in qs
        ]

    return get_or_set_autocomplete(
        "sois",
        statewide=statewide,
        unit_pk=getattr(scope_unit, "pk", None),
        query=q,
        limit=limit,
        compute=_compute,
    )
