"""
Management command: export_mha_nominal_roll

Export a CSV nominal roll of Civil Defence volunteers for the MHA central
database request (State, District, Name, registration number, service type,
concatenated training programmes).

Usage:
    uv run python manage.py export_mha_nominal_roll
    uv run python manage.py export_mha_nominal_roll --output report.csv
    uv run python manage.py export_mha_nominal_roll --include-inactive
"""

from __future__ import annotations

import csv
from pathlib import Path

from django.core.management.base import BaseCommand

from civil_defence_app.personnel.mha_nominal_roll import MHA_CSV_COLUMNS
from civil_defence_app.personnel.mha_nominal_roll import volunteer_to_mha_row
from civil_defence_app.personnel.models import Volunteer

DEFAULT_OUTPUT = (
    Path(__file__).resolve().parents[4] / "mha_nominal_roll_west_bengal.csv"
)


class Command(BaseCommand):
    help = "Export MHA nominal roll CSV (trainings concatenated per volunteer)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            "-o",
            type=str,
            default=str(DEFAULT_OUTPUT),
            help=f"Output CSV path (default: {DEFAULT_OUTPUT})",
        )
        parser.add_argument(
            "--include-inactive",
            action="store_true",
            help="Include de-rostered volunteers (default: active only).",
        )

    def handle(self, *args, **options):
        output_path = Path(options["output"])
        include_inactive: bool = options["include_inactive"]

        qs = Volunteer.objects.select_related("unit").prefetch_related(
            "training_attendances__training_instance__training",
        ).order_by("unit__name", "serial_no")

        if not include_inactive:
            qs = qs.filter(is_active=True)

        count = qs.count()
        self.stdout.write(f"Exporting {count} volunteer(s) …")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=MHA_CSV_COLUMNS)
            writer.writeheader()
            for volunteer in qs.iterator(chunk_size=500):
                writer.writerow(volunteer_to_mha_row(volunteer))

        self.stdout.write(self.style.SUCCESS(f"Wrote {count} rows → {output_path}"))
