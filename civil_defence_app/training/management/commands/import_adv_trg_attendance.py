"""
Management command: import_adv_trg_attendance

Step 2 of importing ``Remaining volunteers in adv trg.xlsx``:

  For each Excel course (already matched to TrainingInstance in Step 1):
    for each volunteer row:
      1. name + phone + district (case-insensitive) → existing Volunteer
      2. else unique name + district → existing Volunteer
      3. else create Volunteer (serial_no = max digit serial in unit + 1)
      then get_or_create TrainingAttendance(volunteer, training_instance)

Usage::

    uv run python manage.py import_adv_trg_attendance
    uv run python manage.py import_adv_trg_attendance --dry-run
    uv run python manage.py import_adv_trg_attendance --apply
    uv run python manage.py import_adv_trg_attendance --apply --limit-courses 3
"""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction

from civil_defence_app.personnel.management.commands.seed_volunteers import (
    normalise_gender,
)
from civil_defence_app.personnel.models import GenderChoice
from civil_defence_app.personnel.models import Volunteer
from civil_defence_app.training.adv_trg_xlsx import ExcelVolunteerRow
from civil_defence_app.training.adv_trg_xlsx import iter_course_volunteer_blocks
from civil_defence_app.training.adv_trg_xlsx import match_course_to_instances
from civil_defence_app.training.adv_trg_xlsx import next_serial_no_for_unit
from civil_defence_app.training.adv_trg_xlsx import normalize_district_key
from civil_defence_app.training.adv_trg_xlsx import normalize_person_name
from civil_defence_app.training.adv_trg_xlsx import normalize_phone_digits
from civil_defence_app.training.adv_trg_xlsx import parse_volunteer_dob
from civil_defence_app.training.adv_trg_xlsx import resolve_unit_name
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingInstance
from civil_defence_app.units.models import Unit

DEFAULT_XLSX_PATH = (
    Path(__file__).resolve().parents[4] / "Remaining volunteers in adv trg.xlsx"
)

ATTENDANCE_NOTE_PREFIX = "adv-trg xlsx"


class Command(BaseCommand):
    help = (
        "Import TrainingAttendance from Remaining volunteers in adv trg.xlsx "
        "(Step 2: match/create volunteers)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--xlsx",
            type=str,
            default=str(DEFAULT_XLSX_PATH),
            help="Path to Remaining volunteers in adv trg.xlsx",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write volunteers / attendances. Default is dry-run.",
        )
        parser.add_argument(
            "--limit-courses",
            type=int,
            default=None,
            help="Process only the first N course blocks (debug).",
        )
        parser.add_argument(
            "--limit-rows",
            type=int,
            default=None,
            help="Process at most N volunteer rows total (debug).",
        )

    def handle(self, *args, **options):
        xlsx_path = Path(options["xlsx"]).expanduser().resolve()
        if not xlsx_path.is_file():
            raise CommandError(f"Workbook not found: {xlsx_path}")

        apply = bool(options["apply"])
        limit_courses = options["limit_courses"]
        limit_rows = options["limit_rows"]

        self.stdout.write(f"Workbook: {xlsx_path}")
        self.stdout.write(f"Mode:     {'APPLY' if apply else 'DRY-RUN'}\n")

        blocks = iter_course_volunteer_blocks(xlsx_path)
        if limit_courses is not None:
            blocks = blocks[:limit_courses]

        instances = self._load_instances()
        unit_by_name, unit_key_map = self._load_units()

        # Per-unit serial caches so multiple creates in one run increment correctly
        serial_cache: dict[int, list[str]] = {}
        # Identity caches to avoid N+1 and to see in-run creates
        # key: (unit_id, norm_name) → list[Volunteer]
        by_name: dict[tuple[int, str], list[Volunteer]] = {}
        self._prime_volunteer_index(by_name)

        stats = {
            "courses": 0,
            "course_unmatched": 0,
            "rows": 0,
            "matched_phone": 0,
            "matched_name_unique": 0,
            "created_volunteers": 0,
            "attendance_created": 0,
            "attendance_exists": 0,
            "skip_no_unit": 0,
            "skip_no_name": 0,
            "skip_ambiguous": 0,
            "skip_no_instance": 0,
        }

        rows_done = 0
        for block in blocks:
            stats["courses"] += 1
            match = match_course_to_instances(block.course, instances)
            if match.instance_pk is None:
                stats["course_unmatched"] += 1
                self.stdout.write(
                    self.style.ERROR(
                        f"No TrainingInstance for {block.course.sheet} "
                        f"R{block.course.start_row} {block.course.title!r}"
                    )
                )
                continue

            instance = TrainingInstance.objects.get(pk=match.instance_pk)

            for vol_row in block.volunteers:
                if limit_rows is not None and rows_done >= limit_rows:
                    break
                rows_done += 1
                stats["rows"] += 1
                self._process_row(
                    vol_row=vol_row,
                    instance=instance,
                    unit_by_name=unit_by_name,
                    unit_key_map=unit_key_map,
                    by_name=by_name,
                    serial_cache=serial_cache,
                    stats=stats,
                    apply=apply,
                )
            if limit_rows is not None and rows_done >= limit_rows:
                break

        self._print_stats(stats, apply=apply)

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def _load_instances(self) -> list[dict]:
        qs = TrainingInstance.objects.select_related("training").order_by("pk")
        return [
            {
                "pk": ti.pk,
                "batch_no": ti.batch_no or "",
                "start_date": ti.start_date,
                "end_date": ti.end_date,
                "training_name": ti.training.name,
            }
            for ti in qs
        ]

    def _load_units(self) -> tuple[dict[str, Unit], dict[str, str]]:
        """Return (exact name→Unit, normalize_district_key→Unit.name)."""
        unit_by_name: dict[str, Unit] = {}
        key_map: dict[str, str] = {}
        for unit in Unit.objects.all():
            unit_by_name[unit.name] = unit
            key_map[normalize_district_key(unit.name)] = unit.name
        return unit_by_name, key_map

    def _prime_volunteer_index(
        self,
        by_name: dict[tuple[int, str], list[Volunteer]],
    ) -> None:
        """Load all volunteers keyed by (unit_id, normalised name)."""
        for vol in Volunteer.objects.only(
            "id", "unit_id", "name", "mobile", "serial_no"
        ).iterator(chunk_size=2000):
            key = (vol.unit_id, normalize_person_name(vol.name))
            by_name.setdefault(key, []).append(vol)

    # ------------------------------------------------------------------
    # Per-row logic
    # ------------------------------------------------------------------

    def _process_row(
        self,
        *,
        vol_row: ExcelVolunteerRow,
        instance: TrainingInstance,
        unit_by_name: dict[str, Unit],
        unit_key_map: dict[str, str],
        by_name: dict[tuple[int, str], list[Volunteer]],
        serial_cache: dict[int, list[str]],
        stats: dict[str, int],
        apply: bool,
    ) -> None:
        name = (vol_row.name or "").strip()
        if not name:
            stats["skip_no_name"] += 1
            return

        unit_name = resolve_unit_name(vol_row.district, unit_key_map)
        if unit_name is None or unit_name not in unit_by_name:
            stats["skip_no_unit"] += 1
            if stats["skip_no_unit"] <= 15:
                self.stdout.write(
                    self.style.WARNING(
                        f"  Unknown district {vol_row.district!r} "
                        f"({vol_row.sheet} R{vol_row.row} {name})"
                    )
                )
            return

        unit = unit_by_name[unit_name]
        norm_name = normalize_person_name(name)
        phone_key = normalize_phone_digits(vol_row.phone)
        candidates = by_name.get((unit.pk, norm_name), [])

        volunteer: Volunteer | None = None
        how = ""

        # Rule 1: name + phone + district
        if phone_key:
            phone_hits = [
                v
                for v in candidates
                if normalize_phone_digits(v.mobile) == phone_key
            ]
            if len(phone_hits) == 1:
                volunteer = phone_hits[0]
                how = "phone"
            elif len(phone_hits) > 1:
                # Still unambiguous enough if all same person duplicates —
                # pick the lowest pk but count as phone match
                volunteer = sorted(phone_hits, key=lambda v: v.pk)[0]
                how = "phone"

        # Rule 2: unique name + district
        if volunteer is None:
            if len(candidates) == 1:
                volunteer = candidates[0]
                how = "name_unique"
            elif len(candidates) > 1:
                stats["skip_ambiguous"] += 1
                if stats["skip_ambiguous"] <= 15:
                    self.stdout.write(
                        self.style.WARNING(
                            f"  Ambiguous name {name!r} in {unit.name} "
                            f"({len(candidates)} rows); skipped "
                            f"{vol_row.sheet} R{vol_row.row}"
                        )
                    )
                return

        created_vol = False
        if volunteer is None:
            # Rule 3: create
            how = "create"
            created_vol = True
            if unit.pk not in serial_cache:
                serial_cache[unit.pk] = list(
                    Volunteer.objects.filter(unit=unit).values_list(
                        "serial_no", flat=True
                    )
                )
            serial_no = next_serial_no_for_unit(serial_cache[unit.pk])
            serial_cache[unit.pk].append(serial_no)

            gender = normalise_gender(vol_row.gender) or GenderChoice.OTHER
            dob = parse_volunteer_dob(vol_row.dob_raw)
            mobile = (vol_row.phone or "").strip()[:60]
            qualification = (vol_row.qualification or "").strip()[:100]
            address = (vol_row.address or "").strip()

            if apply:
                with transaction.atomic():
                    volunteer = Volunteer.objects.create(
                        unit=unit,
                        serial_no=serial_no,
                        name=name[:255],
                        gender=gender,
                        dob=dob,
                        mobile=mobile,
                        qualification=qualification,
                        guardian_address=address,
                        is_active=True,
                    )
            else:
                # Dry-run placeholder so later rows for the same person
                # match instead of counting another create.
                volunteer = Volunteer(
                    pk=-1,
                    unit=unit,
                    serial_no=serial_no,
                    name=name,
                    mobile=mobile,
                )
            by_name.setdefault((unit.pk, norm_name), []).append(volunteer)
            stats["created_volunteers"] += 1
        elif how == "phone":
            stats["matched_phone"] += 1
        elif how == "name_unique":
            stats["matched_name_unique"] += 1

        note_bits = [ATTENDANCE_NOTE_PREFIX, f"{vol_row.sheet} R{vol_row.row}"]
        if vol_row.certificate_no:
            note_bits.append(f"cert={vol_row.certificate_no.strip()}")
        notes = "; ".join(note_bits)

        if not apply:
            if volunteer.pk != -1:
                exists = TrainingAttendance.objects.filter(
                    volunteer_id=volunteer.pk,
                    training_instance_id=instance.pk,
                ).exists()
                if exists:
                    stats["attendance_exists"] += 1
                else:
                    stats["attendance_created"] += 1
            else:
                stats["attendance_created"] += 1
            return

        assert volunteer is not None and volunteer.pk > 0
        _, created_att = TrainingAttendance.objects.get_or_create(
            volunteer=volunteer,
            training_instance=instance,
            defaults={"notes": notes},
        )
        if created_att:
            stats["attendance_created"] += 1
        else:
            stats["attendance_exists"] += 1

    def _print_stats(self, stats: dict[str, int], *, apply: bool) -> None:
        self.stdout.write("\n=== Summary ===")
        self.stdout.write(f"  Mode:                 {'APPLY' if apply else 'DRY-RUN'}")
        for key in (
            "courses",
            "course_unmatched",
            "rows",
            "matched_phone",
            "matched_name_unique",
            "created_volunteers",
            "attendance_created",
            "attendance_exists",
            "skip_no_unit",
            "skip_no_name",
            "skip_ambiguous",
            "skip_no_instance",
        ):
            self.stdout.write(f"  {key}: {stats[key]}")
        if not apply:
            self.stdout.write(
                self.style.WARNING(
                    "\nDry-run only. Re-run with --apply to write volunteers "
                    "and TrainingAttendance rows."
                )
            )
