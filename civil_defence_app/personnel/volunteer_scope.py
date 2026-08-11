"""
Shared volunteer selection scoping for Incident, Training, Bandobust, etc.

Rules (application ``role``, not Django ``is_staff``):
  - Admin (``is_admin_role`` or ``is_superuser``): every active volunteer in the
    State — HQ seeding on a UIC's behalf, multi-unit deployments, HQ training.
  - CCDTI Unit In-Charge (unit pk 26 / slug ``ccdti``): same statewide pool as
    Admin — the institute draws trainees and responders from every district.
  - Other Unit In-Charge users: active volunteers in their unit plus descendants
    (``Unit.managed_unit_ids()``).
"""

from __future__ import annotations

from django.db.models import QuerySet
from django.db.models.functions import Lower

from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.models import Volunteer

# Units whose UIC gets Admin-equivalent statewide selection (people + gear).
# CCDTI = Civil Defence Training Institute (production pk 26, slug ``ccdti``).
STATEWIDE_SCOPE_UNIT_PKS = frozenset({26})
STATEWIDE_SCOPE_UNIT_SLUGS = frozenset({"ccdti"})


def volunteer_name_order(*extra_fields: str):
    """
    Case-insensitive A–Z sort keys for Volunteer querysets.

    PostgreSQL / SQLite string ORDER BY is case-sensitive under common
    collations, so ``"Zebra"`` can sort before ``"apple"``. Wrapping the
    name (and optional unit name) in ``Lower(...)`` makes ``A``/``a``
    equivalent. Pass extra field names (already ``Lower``-wrapped or plain)
    when a through-table needs a different path, e.g. nothing extra for
    Volunteer itself, or callers use :func:`assignment_volunteer_name_order`.

    Returns a tuple suitable for unpacking into ``QuerySet.order_by(...)``.
    """
    # Lower() is evaluated in SQL (LOWER("name")), not in Python.
    return (Lower("name"), Lower("unit__name"), *extra_fields)


def assignment_volunteer_name_order():
    """
    Case-insensitive sort for through-rows that FK to Volunteer as ``volunteer``.

    Used on IncidentAssignment / BandobustAssignment / TrainingAttendance
    Prefetch querysets so detail tables match the volunteer list order.
    """
    return (Lower("volunteer__name"),)


def unit_has_statewide_selection_scope(unit) -> bool:
    """
    Return whether a Unit's UIC should see statewide selection pools.

    Matches by primary key (stable in production) and by slug (safer across
    databases / fixtures that recreate CCDTI with a different pk).
    """
    if unit is None:
        return False
    if getattr(unit, "pk", None) in STATEWIDE_SCOPE_UNIT_PKS:
        return True
    slug = (getattr(unit, "slug", None) or "").strip().lower()
    return slug in STATEWIDE_SCOPE_UNIT_SLUGS


def is_volunteer_selection_admin(user) -> bool:
    """
    Return whether ``user`` may pick any active volunteer statewide.

    True for:
      - application ADMIN role or Django superuser
      - Unit In-Charge of a statewide-scope unit (currently CCDTI)

    Matches Training's historical ``_is_admin`` check so HQ / CCDTI operators
    share the same selection pools as Admin role holders.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False) or getattr(user, "is_admin_role", False):
        return True
    # CCDTI (and any future institute units): UIC sees the full state roster.
    if getattr(user, "is_unit_in_charge", False) and unit_has_statewide_selection_scope(
        getattr(user, "unit", None),
    ):
        return True
    return False


def can_search_volunteers_for_selection(user) -> bool:
    """
    Return whether ``user`` may call the volunteer autocomplete search API.

    Statewide-scope users (Admin / CCDTI UIC) always may. Other UICs need an
    assigned unit so the managed tree has a root.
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
        Requesting user. Admin / CCDTI UIC → statewide; other UIC → managed tree.
    unit :
        Optional root for UIC (or Admin when a form pins a tree). When omitted
        for a UIC, ``user.unit`` is used. Statewide users ignore ``unit`` and
        return every active volunteer. Missing unit for a non-statewide user
        yields an empty queryset so forms cannot leak PKs.
    """
    # Name first (case-insensitive) so autocomplete / chip pickers read A–Z
    # by person; unit name is only a tiebreaker for identical display names.
    base = (
        Volunteer.objects.filter(is_active=True)
        .select_related("unit")
        .order_by(*volunteer_name_order())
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

    Always true for statewide users (Admin / CCDTI). For other UICs, true when
    the managed tree contains more than one unit (parent HQ).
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
        qs = active_volunteers_queryset(user, unit=scope_unit).filter(
            name__icontains=q,
        )[:limit]
        show_unit = volunteer_scope_shows_unit(user, unit=scope_unit)
        return [
            {
                "id": vol.pk,
                "label": volunteer_autocomplete_label(vol, show_unit=show_unit),
            }
            for vol in qs
        ]

    return get_or_set_autocomplete(
        "volunteers",
        statewide=statewide,
        unit_pk=getattr(scope_unit, "pk", None),
        query=q,
        limit=limit,
        compute=_compute,
    )
