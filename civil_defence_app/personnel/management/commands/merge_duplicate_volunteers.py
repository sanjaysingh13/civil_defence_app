"""
Management command: merge_duplicate_volunteers

Find and merge duplicate Volunteer rows using shared helpers in
``personnel.merge_volunteers`` (so the same logic can be called from
shell / scripts / tests without going through manage.py).

Duplicate rules
---------------
1. Same non-empty Aadhaar number.
2. Same Unit + same name (case-insensitive), when Aadhaar values are
   compatible (all blank, or only one distinct non-empty Aadhaar).
   Name+unit clusters with *two different* Aadhaars are skipped.

Merge policy
------------
* Keep the most-populated volunteer (tie-break: lowest pk).
* Personal fields: blank ← donor; if both filled, keep keeper.
* Booleans / choice defaults: True / non-default OR.
* Linked FKs: reassign to keeper; on unique clash keep keeper's row.

Usage
-----
    # Preview only (default — no database writes)
    uv run python manage.py merge_duplicate_volunteers

    # Actually merge
    uv run python manage.py merge_duplicate_volunteers --apply

    # Limit scope
    uv run python manage.py merge_duplicate_volunteers --unit alipurduar
    uv run python manage.py merge_duplicate_volunteers --apply --limit 5
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from civil_defence_app.personnel.merge_volunteers import run_merge
from civil_defence_app.units.models import Unit
from civil_defence_app.personnel.models import Volunteer


class Command(BaseCommand):
    """
    Django management command entry point.

    ``BaseCommand`` gives us ``add_arguments``, ``handle``, and helpers like
    ``self.stdout.write`` / ``self.style.SUCCESS``.  Arguments are defined
    once in ``add_arguments`` and arrive as an ``options`` dict in ``handle``.
    """

    help = (
        "Merge duplicate volunteers (same Aadhaar, or same name+unit with "
        "compatible Aadhaar). Dry-run by default; pass --apply to write."
    )

    def add_arguments(self, parser) -> None:
        # argparse flags: store_true means the flag is False unless present.
        parser.add_argument(
            "--apply",
            action="store_true",
            help=(
                "Persist merges. Without this flag the command only prints "
                "the plan (safe default)."
            ),
        )
        parser.add_argument(
            "--unit",
            type=str,
            default="",
            help=(
                "Only consider volunteers in this unit (slug or exact name). "
                "Omit to scan the whole database."
            ),
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Process at most N duplicate groups (useful for staged runs).",
        )

    def handle(self, *args, **options) -> None:
        apply: bool = bool(options["apply"])
        unit_key: str = (options["unit"] or "").strip()
        limit = options["limit"]

        # Build an optional queryset filter.  Q objects let us OR slug/name
        # matches without writing two separate queries.
        queryset = Volunteer.objects.all()
        if unit_key:
            unit = (
                Unit.objects.filter(Q(slug=unit_key) | Q(name__iexact=unit_key))
                .order_by("pk")
                .first()
            )
            if unit is None:
                raise CommandError(f"No unit found matching {unit_key!r}.")
            queryset = queryset.filter(unit=unit)
            self.stdout.write(f"Scoped to unit: {unit.name} ({unit.slug})")

        if not apply:
            self.stdout.write(
                self.style.WARNING(
                    "DRY-RUN (no writes). Re-run with --apply to persist.",
                ),
            )
        else:
            self.stdout.write(
                self.style.WARNING(
                    "APPLY mode: merges will be written to the database.",
                ),
            )

        result = run_merge(queryset=queryset, apply=apply, limit=limit)

        if result.skipped_name_unit_conflicts:
            self.stdout.write(
                self.style.NOTICE(
                    f"Skipped {result.skipped_name_unit_conflicts} name+unit "
                    "cluster(s) that had conflicting non-empty Aadhaar numbers.",
                ),
            )

        if not result.groups:
            self.stdout.write(self.style.SUCCESS("No duplicate groups found."))
            return

        # Pretty-print each planned (or applied) merge so an operator can
        # audit before / after running with --apply.
        for index, plan in enumerate(result.groups, start=1):
            donor_ids = ", ".join(str(d.pk) for d in plan.donors)
            self.stdout.write("")
            self.stdout.write(
                f"[{index}] keeper=pk:{plan.keeper.pk} "
                f"{plan.keeper.name!r} @ {plan.keeper.unit.name} "
                f"(serial={plan.keeper.serial_no})",
            )
            self.stdout.write(f"    donors=[{donor_ids}]")
            if plan.reason_notes:
                self.stdout.write(f"    notes: {'; '.join(plan.reason_notes)}")
            if plan.field_updates:
                for field_name, (old, new) in sorted(plan.field_updates.items()):
                    self.stdout.write(f"    field {field_name}: {old!r} → {new!r}")
            else:
                self.stdout.write("    field updates: (none — keeper already complete)")
            if apply and plan.linked:
                for label, summary in sorted(plan.linked.items()):
                    self.stdout.write(
                        f"    linked {label}: "
                        f"reassigned={summary.reassigned}, "
                        f"dropped={summary.dropped}",
                    )

        verb = "Merged" if apply else "Would merge"
        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} {len(result.groups)} group(s); "
                f"{sum(len(g.donors) for g in result.groups)} donor row(s).",
            ),
        )
