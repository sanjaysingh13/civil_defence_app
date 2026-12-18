"""
Management command: import_mis_aapda_mitra

Import volunteers from the MIS Portal Excel register and ensure each has an
Aapda Mitra training attendance record.

Usage:
    uv run python manage.py import_mis_aapda_mitra --dry-run
    uv run python manage.py import_mis_aapda_mitra
    uv run python manage.py import_mis_aapda_mitra --xls /path/to/file.xls --limit 50

Matching:
    Existing volunteers are found by normalised Aadhaar number (digits only).
    New volunteers are created under the unit mapped from the District column.
    Existing volunteer profile fields are not updated.

Training:
    Ensures Training(name="Aapda Mitra") exists and links each volunteer via
    TrainingInstance + TrainingAttendance (idempotent get_or_create).
"""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils.text import slugify

from civil_defence_app.personnel.district_maps import MIS_DISTRICT_MAP
from civil_defence_app.personnel.management.commands.seed_volunteers import (
    clean_str,
    normalise_blood_group,
    normalise_gender,
    parse_date,
)
from civil_defence_app.units.models import Unit
from civil_defence_app.personnel.models import Volunteer, normalize_aadhaar
from civil_defence_app.training.models import Training, TrainingAttendance, TrainingInstance
from civil_defence_app.training.parsers import canonical_training_specs

AAPDA_MITRA_NAME = "Aapda Mitra"
ATTENDANCE_NOTES = "MIS Portal import 11.11.2024"
DEFAULT_XLS_PATH = (
    Path(__file__).resolve().parents[4] / "Volunteers in MIS Portal_11.11.2024.xls"
)

CADRE_COLUMN = "Cadre or whether NCC/NYKS/NSS/CD/HG, Ex Servicemen or others"
EMERGENCY_COLUMN = "Contact of family, in case of emergency"


def norm_aadhar(raw) -> str:
    """
    Return a 12-digit Aadhaar or "" if the value cannot be compressed to 12 digits.

    Kept as a thin wrapper so existing call sites (and tests that import this
    name) keep working while the real rule lives on the Volunteer model helper.
    """
    return normalize_aadhaar(raw)


def build_aadhar_index() -> tuple[dict[str, Volunteer], list[str]]:
    """
    Map normalised Aadhaar → Volunteer.

    If duplicate Aadhaar numbers exist in the DB, the first row wins; callers
    should log a warning when duplicates are detected.
    """
    index: dict[str, Volunteer] = {}
    duplicates: list[str] = []
    for vol in Volunteer.objects.select_related("unit").iterator(chunk_size=1000):
        key = norm_aadhar(vol.aadhar_no)
        if not key:
            continue
        if key in index:
            duplicates.append(key)
            continue
        index[key] = vol
    return index, duplicates


def guardian_address_from_row(row: dict) -> str:
    """Combine address and emergency contact into guardian_address blob."""
    parts: list[str] = []
    addr = clean_str(row.get("Address", ""))
    if addr:
        parts.append(addr)
    emergency_s = clean_str(row.get(EMERGENCY_COLUMN, ""))
    if emergency_s:
        parts.append(f"Emergency contact: {emergency_s}")
    return "\n".join(parts)


def print_unit_report(
    command: BaseCommand,
    excel_districts: list[str],
    db_unit_names: set[str],
) -> dict[str, int]:
    """
    Print pre-flight district → unit mapping report.

    Returns row counts per Excel district (for summary).
    """
    command.stdout.write("\n=== Unit mapping report ===\n")

    unmapped = [d for d in excel_districts if d not in MIS_DISTRICT_MAP]
    if unmapped:
        command.stdout.write(command.style.ERROR("Unmapped Excel districts (rows will be SKIPPED):"))
        for d in unmapped:
            command.stdout.write(f"  ERROR  {d!r}")

    mapped_targets: dict[str, list[str]] = {}
    for district in excel_districts:
        db_name = MIS_DISTRICT_MAP.get(district)
        if db_name:
            mapped_targets.setdefault(db_name, []).append(district)

    command.stdout.write("\nExcel district → DB unit:")
    for district in sorted(excel_districts):
        db_name = MIS_DISTRICT_MAP.get(district)
        if db_name is None:
            command.stdout.write(f"  SKIP   {district!r} → (none)")
        elif district.upper().replace(" ", "") != db_name.replace(" ", ""):
            command.stdout.write(f"  VARIANT {district!r} → {db_name!r}")
        else:
            command.stdout.write(f"  OK     {district!r} → {db_name!r}")

    missing_in_db = {t for t in mapped_targets if t not in db_unit_names}
    if missing_in_db:
        command.stdout.write(command.style.WARNING("\nDB units to be created (get_or_create):"))
        for name in sorted(missing_in_db):
            command.stdout.write(f"  WARN   {name!r}")

    excel_db_targets = set(mapped_targets)
    db_only = db_unit_names - excel_db_targets
    if db_only:
        command.stdout.write("\nDB units with no Excel district in this file:")
        for name in sorted(db_only):
            command.stdout.write(f"  INFO   {name!r}")

    return {}


class Command(BaseCommand):
    help = (
        "Import MIS Portal volunteers and assign Aapda Mitra training "
        "(match existing by Aadhaar, create missing volunteers)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print unit report and projected counts without writing to the database.",
        )
        parser.add_argument(
            "--xls",
            type=str,
            default=str(DEFAULT_XLS_PATH),
            help="Path to MIS Portal .xls / .xlsx file.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Process at most N data rows (for debugging).",
        )
        parser.add_argument(
            "--skip-unit-report",
            action="store_true",
            help="Skip the pre-flight unit mapping report.",
        )

    def handle(self, *args, **options):
        dry_run: bool = options["dry_run"]
        xls_path = Path(options["xls"])
        limit: int | None = options["limit"]
        skip_report: bool = options["skip_unit_report"]

        if not xls_path.exists():
            self.stderr.write(self.style.ERROR(f"File not found: {xls_path}"))
            return

        try:
            import pandas as pd
        except ImportError:
            self.stderr.write(self.style.ERROR("pandas is required. Run: uv add pandas xlrd"))
            return

        self.stdout.write(f"Loading {xls_path} …")
        df = pd.read_excel(xls_path)
        if limit is not None:
            df = df.head(limit)
        self.stdout.write(self.style.SUCCESS(f"  → {len(df)} rows"))

        excel_districts = sorted(df["District"].dropna().astype(str).str.strip().unique().tolist())
        db_unit_names = set(Unit.objects.values_list("name", flat=True))

        if not skip_report:
            print_unit_report(self, excel_districts, db_unit_names)

        aadhar_index, dup_aadhars = build_aadhar_index()
        if dup_aadhars:
            self.stdout.write(
                self.style.WARNING(
                    f"\nWARN: {len(dup_aadhars)} duplicate Aadhaar(s) in DB; first match used.",
                ),
            )

        aapda_spec = next(s for s in canonical_training_specs() if s["name"] == AAPDA_MITRA_NAME)
        aapda_training: Training | None = None
        if not dry_run:
            aapda_training, _ = Training.objects.get_or_create(
                name=aapda_spec["name"],
                defaults={
                    "training_type": aapda_spec["training_type"],
                    "description": aapda_spec["description"],
                },
            )

        unit_cache: dict[str, Unit] = {}
        stats = {
            "rows_processed": 0,
            "skipped_unmapped_district": 0,
            "skipped_no_aadhar": 0,
            "volunteers_found": 0,
            "volunteers_created": 0,
            "training_already": 0,
            "training_added": 0,
            "errors": 0,
        }

        records = df.to_dict(orient="records")
        for i, row in enumerate(records, start=1):
            stats["rows_processed"] += 1
            if i % 500 == 0:
                self.stdout.write(f"  … processed {i}/{len(records)}")

            district = clean_str(row.get("District", ""))
            db_unit_name = MIS_DISTRICT_MAP.get(district)
            if not db_unit_name:
                stats["skipped_unmapped_district"] += 1
                continue

            aadhar_norm = norm_aadhar(row.get("Aadhar Number"))
            if not aadhar_norm:
                stats["skipped_no_aadhar"] += 1
                continue

            if dry_run:
                vol = aadhar_index.get(aadhar_norm)
                if vol is None:
                    stats["volunteers_created"] += 1
                else:
                    stats["volunteers_found"] += 1
                    if vol.training_attendances.filter(
                        training_instance__training__name=AAPDA_MITRA_NAME,
                    ).exists():
                        stats["training_already"] += 1
                    else:
                        stats["training_added"] += 1
                continue

            try:
                with transaction.atomic():
                    unit = unit_cache.get(db_unit_name)
                    if unit is None:
                        unit, _ = Unit.objects.get_or_create(
                            name=db_unit_name,
                            defaults={"slug": slugify(db_unit_name)},
                        )
                        unit_cache[db_unit_name] = unit

                    vol = aadhar_index.get(aadhar_norm)
                    if vol is None:
                        mis_id = clean_str(row.get("MIS id", ""))
                        serial_no = mis_id or clean_str(row.get("Sl No", "")) or aadhar_norm
                        skills = clean_str(row.get("Skills", ""))
                        cadre = clean_str(row.get(CADRE_COLUMN, ""))
                        extra = skills
                        if cadre:
                            extra = f"{extra}\nCadre: {cadre}".strip() if extra else f"Cadre: {cadre}"

                        vol = Volunteer.objects.create(
                            unit=unit,
                            serial_no=serial_no,
                            name=clean_str(row.get("Name", "")) or "UNKNOWN",
                            gender=normalise_gender(row.get("Gender")),
                            blood_group=normalise_blood_group(row.get("Blood Group")),
                            dob=parse_date(row.get("Date of Birth")),
                            mobile=clean_str(row.get("Mobile", "")),
                            email=clean_str(row.get("Email", "")),
                            aadhar_no=aadhar_norm,
                            qualification=clean_str(row.get("Educational qualification", "")),
                            guardian_address=guardian_address_from_row(row),
                            extra_activities=extra,
                            is_active=True,
                        )
                        aadhar_index[aadhar_norm] = vol
                        stats["volunteers_created"] += 1
                    else:
                        stats["volunteers_found"] += 1

                    if vol.training_attendances.filter(
                        training_instance__training__name=AAPDA_MITRA_NAME,
                    ).exists():
                        stats["training_already"] += 1
                        continue

                    assert aapda_training is not None
                    batch_no = f"IMPORT-U{vol.unit_id}-T{aapda_training.pk}"
                    inst, _ = TrainingInstance.objects.get_or_create(
                        training=aapda_training,
                        unit=vol.unit,
                        batch_no=batch_no[:100],
                        defaults={
                            "location": "",
                            "start_date": None,
                            "end_date": None,
                            "notes": "MIS Portal import; dates not specified.",
                        },
                    )
                    _, created_att = TrainingAttendance.objects.get_or_create(
                        volunteer=vol,
                        training_instance=inst,
                        defaults={"notes": ATTENDANCE_NOTES},
                    )
                    if created_att:
                        stats["training_added"] += 1
                    else:
                        stats["training_already"] += 1

            except Exception as exc:
                stats["errors"] += 1
                self.stderr.write(
                    self.style.WARNING(f"  Row {i} (district={district!r}): {exc}"),
                )

        self.stdout.write("\n" + "─" * 55)
        for key, val in stats.items():
            self.stdout.write(f"  {key}: {val}")
        self.stdout.write("─" * 55)
        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN — no database writes."))
        else:
            self.stdout.write(self.style.SUCCESS("Done."))
