"""
Reusable helpers to find and merge duplicate Volunteer rows.

Duplicate rules
---------------
1. Same non-empty Aadhaar number (``aadhar_no``), regardless of name/unit.
2. Same Unit + same name (case-insensitive), when Aadhaar values are
   compatible: all blank, or exactly one distinct non-empty Aadhaar among
   the group.  If two or more *different* non-empty Aadhaars appear under
   the same name+unit, that name+unit cluster is skipped (Aadhaar-only
   groups may still merge those rows separately).

Merge policy (chosen when the command was designed)
---------------------------------------------------
* **Keeper**: volunteer with the most "populated" personal fields
  (tie-break: lowest primary key).
* **Scalar fields**: fill blanks on the keeper from donors; if both sides
  already have a non-empty value, keep the keeper's.
* **Booleans / choice defaults**: treat ``True`` / non-default as populated;
  merge with logical OR (``True`` wins; non-default choice wins when the
  keeper still has the empty default).
* **Linked rows** (incident assignments, training attendances, office-duty
  months, Bandobust assignments): rewrite the FK to the keeper.  If a unique
  constraint would clash, keep the keeper's row and delete the donor's.

Safety
------
Callers should run in dry-run mode first.  The management command defaults
to dry-run and only writes when ``--apply`` is passed.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable

from django.db import transaction
from django.db.models import QuerySet

from civil_defence_app.bandobust.models import BandobustAssignment
from civil_defence_app.incidents.models import IncidentAssignment
from civil_defence_app.personnel.models import (
    BloodGroupChoice,
    CategoryChoice,
    GenderChoice,
    Volunteer,
    VolunteerOfficeDutyMonth,
)
from civil_defence_app.training.models import TrainingAttendance

# ─────────────────────────────────────────────────────────────────────────────
# FIELD METADATA
#
# Django models store every column as a Python attribute.  For merging we need
# to know which attributes are "personal details" (copied onto the keeper) and
# how to decide whether a value counts as populated.
#
# We deliberately exclude:
#   * pk / id          — identity of the retained row
#   * unit, serial_no  — organisational keys; keeper keeps its own
#   * created_at / updated_at — managed by TimeStampedModel
# ─────────────────────────────────────────────────────────────────────────────

# Char/Text fields where "" (or whitespace-only) means "empty".
_STRING_FIELDS: tuple[str, ...] = (
    "block",
    "name",
    "mobile",
    "email",
    "guardian_address",
    "aadhar_no",
    "hrms_id",
    "qualification",
    "bank_details",
    "basic_training_details",
    "special_training_details",
    "extra_activities",
    "exceptional_performance",
    "documents_ref",
    "deroster_reason",
)

# Date fields that may be NULL when the source data had no usable value.
_NULLABLE_DATE_FIELDS: tuple[str, ...] = (
    "dob",
    "date_60",
    "registration_date",
    "derostered_on",
)

# Boolean fields where True is the meaningful / "populated" signal.
# Merge uses logical OR so any True in the group survives on the keeper.
_OR_BOOL_FIELDS: tuple[str, ...] = (
    "swasthya_sathi",
    "computer_knowledge",
    "is_active",
)

# Choice fields whose model default means "unknown / not filled in".
# A non-default value from a donor fills the keeper when the keeper still
# has the empty default; if both are non-default and differ, keeper wins.
_CHOICE_EMPTY_DEFAULTS: dict[str, str] = {
    "gender": GenderChoice.OTHER,
    "category": CategoryChoice.GENERAL,
    "blood_group": BloodGroupChoice.UNKNOWN,
}


# ─────────────────────────────────────────────────────────────────────────────
# RESULT DATACLASSES
#
# Plain Python objects (not Django models) that describe what a merge would
# do.  The management command prints these; tests assert against them.
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class LinkedMoveSummary:
    """
    Counts of how linked (FK) rows were handled for one donor → keeper move.

    ``reassigned`` = FK updated to the keeper.
    ``dropped``    = donor row deleted because the keeper already had an
                     equivalent unique row (same incident / training / month).
    """

    reassigned: int = 0
    dropped: int = 0


@dataclass
class MergeGroupPlan:
    """
    One connected set of duplicate volunteers and the planned outcome.

    ``keeper`` is the row that will survive.  ``donors`` are deleted after
    their useful field values and linked rows are absorbed.
    """

    keeper: Volunteer
    donors: list[Volunteer]
    reason_notes: list[str] = field(default_factory=list)
    # Populated only after apply_merge_group() runs (or during dry-run preview
    # of field diffs).  Keys are field names; values are (old, new).
    field_updates: dict[str, tuple[object, object]] = field(default_factory=dict)
    linked: dict[str, LinkedMoveSummary] = field(default_factory=dict)


@dataclass
class MergeRunResult:
    """Aggregate outcome of scanning (and optionally applying) all groups."""

    groups: list[MergeGroupPlan] = field(default_factory=list)
    applied: bool = False
    skipped_name_unit_conflicts: int = 0


# ─────────────────────────────────────────────────────────────────────────────
# POPULATION SCORING & FIELD HELPERS
# ─────────────────────────────────────────────────────────────────────────────


def _is_string_populated(value: object) -> bool:
    """
    Return True when a Char/Text value has real content.

    Django CharFields with blank=True store "" for missing data.  Callers
    sometimes leave trailing spaces, so we strip before testing.
    """
    if value is None:
        return False
    return bool(str(value).strip())


def population_score(volunteer: Volunteer) -> int:
    """
    Count how many personal-detail fields look "filled in".

    The volunteer with the highest score becomes the keeper.  Scoring rules
    mirror the merge rules so "most complete profile" is well-defined:

    * strings / dates  → non-empty / non-NULL
    * OR-booleans      → True counts as one point
    * choice defaults  → only non-default values count
    """
    score = 0

    for name in _STRING_FIELDS:
        if _is_string_populated(getattr(volunteer, name)):
            score += 1

    for name in _NULLABLE_DATE_FIELDS:
        if getattr(volunteer, name) is not None:
            score += 1

    for name in _OR_BOOL_FIELDS:
        if getattr(volunteer, name) is True:
            score += 1

    for name, empty_default in _CHOICE_EMPTY_DEFAULTS.items():
        if getattr(volunteer, name) != empty_default:
            score += 1

    return score


def choose_keeper(volunteers: Iterable[Volunteer]) -> Volunteer:
    """
    Pick the survivor of a duplicate group.

    Sort key: highest population_score first, then lowest pk as a stable
    tie-break so repeated runs pick the same keeper.
    """
    ordered = sorted(
        volunteers,
        key=lambda v: (-population_score(v), v.pk),
    )
    return ordered[0]


def compute_personal_field_updates(
    keeper: Volunteer,
    donors: Iterable[Volunteer],
) -> dict[str, tuple[object, object]]:
    """
    Compute the personal-detail union **without** mutating any model instance.

    Returns ``{field_name: (old_value, new_value)}`` for fields that would
    change on the keeper.  Dry-run uses this for logging; ``apply`` uses it
    then writes via ``apply_personal_field_updates``.
    """
    donor_list = list(donors)
    changes: dict[str, tuple[object, object]] = {}

    # ── Strings: blank keeper ← first non-blank donor; else keeper wins ──
    for name in _STRING_FIELDS:
        old = getattr(keeper, name)
        if _is_string_populated(old):
            continue
        for donor in donor_list:
            donor_val = getattr(donor, name)
            if _is_string_populated(donor_val):
                # Strip so Aadhaar / mobile do not keep accidental whitespace.
                changes[name] = (old, str(donor_val).strip())
                break

    # ── Nullable dates: NULL keeper ← first non-NULL donor ───────────────
    for name in _NULLABLE_DATE_FIELDS:
        old = getattr(keeper, name)
        if old is not None:
            continue
        for donor in donor_list:
            donor_val = getattr(donor, name)
            if donor_val is not None:
                changes[name] = (old, donor_val)
                break

    # ── Booleans: logical OR across the whole group ──────────────────────
    for name in _OR_BOOL_FIELDS:
        old = getattr(keeper, name)
        new = bool(old)
        for donor in donor_list:
            new = new or bool(getattr(donor, name))
        if new != bool(old):
            changes[name] = (old, new)

    # ── Choice fields: fill empty-default from a non-default donor ───────
    for name, empty_default in _CHOICE_EMPTY_DEFAULTS.items():
        old = getattr(keeper, name)
        if old != empty_default:
            # Keeper already has a real choice — keep it (rule 2c).
            continue
        for donor in donor_list:
            donor_val = getattr(donor, name)
            if donor_val != empty_default:
                changes[name] = (old, donor_val)
                break

    return changes


def apply_personal_field_updates(
    keeper: Volunteer,
    changes: dict[str, tuple[object, object]],
) -> None:
    """
    Write computed ``(old, new)`` pairs onto the keeper instance in memory.

    Does **not** call ``save()`` — the surrounding transaction decides when
    to persist so linked-row rewrites and the volunteer update commit together.
    """
    for name, (_old, new) in changes.items():
        setattr(keeper, name, new)


# ─────────────────────────────────────────────────────────────────────────────
# DUPLICATE DETECTION (UNION-FIND)
#
# Union-Find (Disjoint Set Union) is a classic algorithm for clustering:
# each volunteer starts in its own set; we "union" two sets whenever a
# duplicate rule says they are the same person.  At the end, every set with
# 2+ members is a merge group.
# ─────────────────────────────────────────────────────────────────────────────


class _UnionFind:
    """
    Tiny in-memory Union-Find keyed by volunteer primary keys.

    ``parent[x] = x`` means x is a root.  Path compression in ``find`` keeps
    lookups nearly O(1) even for large groups.
    """

    def __init__(self, pks: Iterable[int]) -> None:
        # Each volunteer begins as the representative of its own set.
        self.parent: dict[int, int] = {pk: pk for pk in pks}

    def find(self, pk: int) -> int:
        # Walk (and flatten) the parent chain until we reach the root.
        while self.parent[pk] != pk:
            self.parent[pk] = self.parent[self.parent[pk]]
            pk = self.parent[pk]
        return pk

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # Attach one root under the other — order does not matter here
            # because choose_keeper() decides the survivor later.
            self.parent[rb] = ra


def find_duplicate_groups(
    queryset: QuerySet[Volunteer] | None = None,
) -> tuple[list[list[Volunteer]], int]:
    """
    Scan volunteers and return connected duplicate clusters.

    Parameters
    ----------
    queryset:
        Optional filtered queryset (e.g. one unit).  Defaults to all rows.
        Always ``select_related("unit")`` for readable logging.

    Returns
    -------
    groups:
        Each inner list has 2+ Volunteer instances that should be merged.
    skipped_name_unit_conflicts:
        How many name+unit clusters were skipped because they contained
        two or more distinct non-empty Aadhaar numbers.
    """
    # Materialise once so we can index by pk and iterate multiple times
    # without hitting the database again.
    qs = queryset if queryset is not None else Volunteer.objects.all()
    volunteers = list(qs.select_related("unit").order_by("pk"))
    if not volunteers:
        return [], 0

    by_pk = {v.pk: v for v in volunteers}
    uf = _UnionFind(by_pk.keys())

    # ── Rule 1: same non-empty Aadhaar ───────────────────────────────────
    # defaultdict(list) auto-creates an empty list the first time we see a key.
    by_aadhar: dict[str, list[int]] = defaultdict(list)
    for vol in volunteers:
        aadhar = (vol.aadhar_no or "").strip()
        if aadhar:
            by_aadhar[aadhar].append(vol.pk)
    for pks in by_aadhar.values():
        # Union every member onto the first — one pass links the whole clique.
        for pk in pks[1:]:
            uf.union(pks[0], pk)

    # ── Rule 2: same unit + case-insensitive name (compatible Aadhaar) ───
    by_name_unit: dict[tuple[int, str], list[Volunteer]] = defaultdict(list)
    for vol in volunteers:
        key = (vol.unit_id, (vol.name or "").strip().casefold())
        by_name_unit[key].append(vol)

    skipped_conflicts = 0
    for group in by_name_unit.values():
        if len(group) < 2:
            continue
        # Collect distinct non-empty Aadhaars inside this name+unit bucket.
        distinct = {
            (v.aadhar_no or "").strip()
            for v in group
            if (v.aadhar_no or "").strip()
        }
        if len(distinct) > 1:
            # Different people who happen to share a name — do not merge via
            # this rule.  Identical-Aadhaar pairs elsewhere may still link.
            skipped_conflicts += 1
            continue
        for vol in group[1:]:
            uf.union(group[0].pk, vol.pk)

    # ── Collect components with 2+ members ───────────────────────────────
    components: dict[int, list[Volunteer]] = defaultdict(list)
    for pk, vol in by_pk.items():
        components[uf.find(pk)].append(vol)

    groups = [members for members in components.values() if len(members) >= 2]
    # Stable order for reproducible CLI output / tests.
    groups.sort(key=lambda members: min(v.pk for v in members))
    return groups, skipped_conflicts


# ─────────────────────────────────────────────────────────────────────────────
# LINKED-TABLE REWRITES
#
# Three models point at Volunteer via ForeignKey:
#   * IncidentAssignment      — unique (incident, volunteer)
#   * TrainingAttendance      — unique (volunteer, training_instance)
#   * VolunteerOfficeDutyMonth — unique (volunteer, year, month)
#   * BandobustAssignment     — unique (bandobust, volunteer)
#
# When moving a donor onto the keeper we must either UPDATE the FK or DELETE
# the donor row if the keeper already owns the unique key.  IncidentAssignment
# and BandobustAssignment use on_delete=PROTECT, so donors cannot be deleted
# until their assignments are cleared or reassigned.
# ─────────────────────────────────────────────────────────────────────────────


def _reassign_incident_assignments(
    keeper: Volunteer,
    donor: Volunteer,
) -> LinkedMoveSummary:
    """Point donor incident assignments at the keeper; drop unique clashes."""
    summary = LinkedMoveSummary()
    # Prefetch keeper's incident ids once — O(1) membership tests below.
    keeper_incident_ids = set(
        IncidentAssignment.objects.filter(volunteer=keeper).values_list(
            "incident_id",
            flat=True,
        ),
    )
    for assignment in IncidentAssignment.objects.filter(volunteer=donor):
        if assignment.incident_id in keeper_incident_ids:
            # Keeper already deployed on this incident — drop the duplicate.
            assignment.delete()
            summary.dropped += 1
        else:
            assignment.volunteer = keeper
            assignment.save(update_fields=["volunteer"])
            keeper_incident_ids.add(assignment.incident_id)
            summary.reassigned += 1
    return summary


def _reassign_training_attendances(
    keeper: Volunteer,
    donor: Volunteer,
) -> LinkedMoveSummary:
    """Point donor training attendances at the keeper; drop unique clashes."""
    summary = LinkedMoveSummary()
    keeper_instance_ids = set(
        TrainingAttendance.objects.filter(volunteer=keeper).values_list(
            "training_instance_id",
            flat=True,
        ),
    )
    for attendance in TrainingAttendance.objects.filter(volunteer=donor):
        if attendance.training_instance_id in keeper_instance_ids:
            attendance.delete()
            summary.dropped += 1
        else:
            attendance.volunteer = keeper
            attendance.save(update_fields=["volunteer"])
            keeper_instance_ids.add(attendance.training_instance_id)
            summary.reassigned += 1
    return summary


def _reassign_office_duty_months(
    keeper: Volunteer,
    donor: Volunteer,
) -> LinkedMoveSummary:
    """Point donor office-duty months at the keeper; drop unique clashes."""
    summary = LinkedMoveSummary()
    keeper_months = set(
        VolunteerOfficeDutyMonth.objects.filter(volunteer=keeper).values_list(
            "year",
            "month",
        ),
    )
    for row in VolunteerOfficeDutyMonth.objects.filter(volunteer=donor):
        key = (row.year, row.month)
        if key in keeper_months:
            # Keep the keeper's days_worked / recorded_by; discard donor's.
            row.delete()
            summary.dropped += 1
        else:
            row.volunteer = keeper
            row.save(update_fields=["volunteer"])
            keeper_months.add(key)
            summary.reassigned += 1
    return summary


def _reassign_bandobust_assignments(
    keeper: Volunteer,
    donor: Volunteer,
) -> LinkedMoveSummary:
    """Point donor Bandobust assignments at the keeper; drop unique clashes."""
    summary = LinkedMoveSummary()
    keeper_duty_ids = set(
        BandobustAssignment.objects.filter(volunteer=keeper).values_list(
            "bandobust_id",
            flat=True,
        ),
    )
    for assignment in BandobustAssignment.objects.filter(volunteer=donor):
        if assignment.bandobust_id in keeper_duty_ids:
            assignment.delete()
            summary.dropped += 1
        else:
            assignment.volunteer = keeper
            assignment.save(update_fields=["volunteer"])
            keeper_duty_ids.add(assignment.bandobust_id)
            summary.reassigned += 1
    return summary


def _merge_linked_summaries(
    into: dict[str, LinkedMoveSummary],
    label: str,
    piece: LinkedMoveSummary,
) -> None:
    """Accumulate per-relation counters across multiple donors."""
    current = into.setdefault(label, LinkedMoveSummary())
    current.reassigned += piece.reassigned
    current.dropped += piece.dropped


# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC MERGE API
# ─────────────────────────────────────────────────────────────────────────────


def plan_merge_group(members: list[Volunteer]) -> MergeGroupPlan:
    """
    Decide keeper / donors and preview personal-field updates.

    Does not mutate instances or touch linked tables.  Safe for dry-run.
    """
    if len(members) < 2:
        raise ValueError("A merge group needs at least two volunteers.")

    keeper = choose_keeper(members)
    donors = [v for v in members if v.pk != keeper.pk]
    field_updates = compute_personal_field_updates(keeper, donors)

    notes: list[str] = []
    aadhars = sorted(
        {
            (v.aadhar_no or "").strip()
            for v in members
            if (v.aadhar_no or "").strip()
        },
    )
    if aadhars:
        notes.append(f"aadhaar={','.join(aadhars)}")
    names = sorted({(v.name or "").strip() for v in members})
    units = sorted({v.unit.name for v in members})
    notes.append(f"names={names!r}")
    notes.append(f"units={units!r}")

    return MergeGroupPlan(
        keeper=keeper,
        donors=donors,
        reason_notes=notes,
        field_updates=field_updates,
    )


def apply_merge_group(plan: MergeGroupPlan) -> MergeGroupPlan:
    """
    Persist one merge group inside a single database transaction.

    Steps:
      1. Apply personal field union and ``save()`` the keeper.
      2. For each donor, rewrite / drop linked rows, then ``delete()`` donor.
    """
    with transaction.atomic():
        # Recompute from current DB-backed instances so apply is self-contained
        # even if the plan was built earlier in the process.
        plan.field_updates = compute_personal_field_updates(
            plan.keeper,
            plan.donors,
        )
        apply_personal_field_updates(plan.keeper, plan.field_updates)
        plan.keeper.save()

        plan.linked = {}
        for donor in plan.donors:
            _merge_linked_summaries(
                plan.linked,
                "incident_assignments",
                _reassign_incident_assignments(plan.keeper, donor),
            )
            _merge_linked_summaries(
                plan.linked,
                "training_attendances",
                _reassign_training_attendances(plan.keeper, donor),
            )
            _merge_linked_summaries(
                plan.linked,
                "office_duty_months",
                _reassign_office_duty_months(plan.keeper, donor),
            )
            _merge_linked_summaries(
                plan.linked,
                "bandobust_assignments",
                _reassign_bandobust_assignments(plan.keeper, donor),
            )
            donor.delete()

    return plan


def run_merge(
    *,
    queryset: QuerySet[Volunteer] | None = None,
    apply: bool = False,
    limit: int | None = None,
) -> MergeRunResult:
    """
    Find all duplicate groups (optionally limited) and plan or apply merges.

    Parameters
    ----------
    queryset:
        Optional Volunteer filter (e.g. one unit).
    apply:
        False → dry-run (plan only, no writes).
        True  → write merges inside transactions.
    limit:
        Process at most this many groups (useful for staged cleanups).
    """
    groups, skipped = find_duplicate_groups(queryset)
    if limit is not None:
        groups = groups[: max(0, limit)]

    result = MergeRunResult(skipped_name_unit_conflicts=skipped, applied=apply)
    for members in groups:
        plan = plan_merge_group(members)
        if apply:
            apply_merge_group(plan)
        result.groups.append(plan)
    return result
