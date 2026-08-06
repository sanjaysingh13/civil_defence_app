"""
Management command: seed_initial_maintenance

Usage:
    uv run python manage.py seed_initial_maintenance
    uv run python manage.py seed_initial_maintenance --dry-run

What it does (current programme rule):
  For every Equipment row with **no** EquipmentMaintenanceLog yet and a linked
  EquipmentType:
    • next_due_date = 1 July 2026 + scheduled_maintenance_periodicity months
    • last_check_date left null (no fake inspection log)
    • functional items kept / aligned to status OK

  Never-inspected items are fit by default and are **not** treated as overdue
  until that first next_due_date passes.

Idempotent: re-running only updates rows whose next_due_date / status still
need aligning.

Run order:
    seed_equipment → seed_equipment_types → THIS COMMAND
"""

from django.core.management.base import BaseCommand

from civil_defence_app.equipment.default_maintenance import (
    backfill_first_next_due_for_unlogged,
)
from civil_defence_app.equipment.models import INITIAL_MAINTENANCE_BASELINE


class Command(BaseCommand):
    """
    Backfill first next_due_date for equipment that has never been logged.
    """

    help = (
        "Set next_due_date = 1 July 2026 + type periodicity for equipment "
        "with no maintenance logs (default OK starting state)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Print how many rows would be updated without writing.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        self.stdout.write(f"Baseline  : {INITIAL_MAINTENANCE_BASELINE}")
        self.stdout.write(f"Dry run   : {dry_run}\n")

        stats = backfill_first_next_due_for_unlogged(dry_run=dry_run)

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"[DRY ] Would update {stats['updated']} Equipment rows "
                    f"(next_due_date / status). "
                    f"{stats['skipped_unchanged']} already correct."
                )
            )
            self.stdout.write(self.style.WARNING("DRY RUN — no records written."))
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"Updated {stats['updated']} Equipment rows "
                f"({stats['skipped_unchanged']} already correct)."
            )
        )
        self.stdout.write(self.style.SUCCESS("Done."))
