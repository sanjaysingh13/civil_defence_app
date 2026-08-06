"""
Management command: import_kolkata_modern_equipment

Import yellow-highlighted equipment rows from ``Modern Equipment of Kolkata.xlsx``
into ``HQ-Unit, Kolkata``.

Usage:
    uv run python manage.py import_kolkata_modern_equipment --dry-run
    uv run python manage.py import_kolkata_modern_equipment

Only rows with yellow cell fill (``FFFFFF00``) are imported.  Civil Defence
Rescue Vehicle rows in the same file are routed to Fleet when highlighted;
currently those rows are not yellow in the source file.
"""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand
from django.utils.text import slugify
from openpyxl import load_workbook

from civil_defence_app.equipment.management.commands.seed_equipment import (
    EQUIP_META,
    clean_equip_name,
    safe_int,
)
from civil_defence_app.equipment.models import Equipment, EquipmentStatus, EquipmentType
from civil_defence_app.equipment.models import first_maintenance_due_date
from civil_defence_app.fleet.models import Vehicle, VehicleStatus, VehicleType
from civil_defence_app.personnel.models import Unit

HQ_UNIT_NAME = "HQ-Unit, Kolkata"
YELLOW_RGB = "FFFFFF00"
DEFAULT_XLSX_PATH = Path(__file__).resolve().parents[4] / "Modern Equipment of Kolkata.xlsx"
DATA_START_ROW = 7

# Excel label → canonical EQUIP_META key (spelling / suffix variants in Kolkata file).
EXCEL_NAME_ALIASES: dict[str, str] = {
    "Fixe Pulley": "Fixe Pully",
    "Tandem Pulley": "Tandem Pully",
    "Manual Ascender (Left & Right) (pair)": "Manual Ascender (Left & Right)",
    "Mitton Gloves (Pair)": "Mitton Gloves",
    "Heavy Duty Working Gloves (Pair)": "Heavy Duty Working Gloves",
    "Boot Hard Toes (Gum Boot) (Pair)": "Boot Hard Toes (Gum Boot)",
    "INF Boat along with Accesssories": "INF Boat along with Accessories",
}

FLEET_ITEM_MAP: dict[str, VehicleType] = {
    "Civil Defence Rescue Vehicle (Big)": VehicleType.BIG_CDRV,
    "Civil Defence Rescue Vehicle (Mini)": VehicleType.MINI_CDRV,
}


def is_yellow_row(ws, row_num: int) -> bool:
    """True if any cell in the row has Excel yellow fill ``FFFFFF00``."""
    for col in range(1, 7):
        cell = ws.cell(row=row_num, column=col)
        fill = cell.fill
        if fill and fill.fgColor and fill.fgColor.type == "rgb":
            if fill.fgColor.rgb == YELLOW_RGB:
                return True
    return False


def resolve_equip_meta(raw_name: str) -> tuple[str, str, str] | None:
    """
    Map a spreadsheet item label to ``(canonical_name, short_code, category)``.

    Returns None if the name is unknown after alias normalisation.
    """
    cleaned = clean_equip_name(raw_name)
    canonical = EXCEL_NAME_ALIASES.get(cleaned, cleaned)
    meta = EQUIP_META.get(canonical)
    if meta is None:
        return None
    code, category = meta
    return canonical, code, category


def parse_yellow_rows(xlsx_path: Path) -> list[dict]:
    """Return yellow-highlighted equipment rows from the Kolkata modern register."""
    wb = load_workbook(xlsx_path, data_only=True)
    ws = wb.active
    records: list[dict] = []

    for row_num in range(DATA_START_ROW, ws.max_row + 1):
        if not is_yellow_row(ws, row_num):
            continue

        raw_name = ws.cell(row=row_num, column=3).value
        if raw_name is None or str(raw_name).strip() == "":
            continue

        records.append(
            {
                "row_num": row_num,
                "sl_no": ws.cell(row=row_num, column=2).value,
                "item_name": clean_equip_name(raw_name),
                "total": safe_int(ws.cell(row=row_num, column=4).value),
                "functional": safe_int(ws.cell(row=row_num, column=5).value),
                "remarks": clean_equip_name(ws.cell(row=row_num, column=6).value or ""),
            },
        )

    return records


def ensure_equipment_type(canonical_name: str, category: str) -> EquipmentType:
    """Get or create the EquipmentType for a canonical register name."""
    et, _ = EquipmentType.objects.get_or_create(
        name=canonical_name,
        defaults={"category": category, "description": ""},
    )
    return et


class Command(BaseCommand):
    help = (
        "Import yellow-highlighted rows from Modern Equipment of Kolkata.xlsx "
        f"into {HQ_UNIT_NAME}."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--xlsx",
            type=str,
            default=str(DEFAULT_XLSX_PATH),
            help="Path to Modern Equipment of Kolkata.xlsx",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Parse and report without writing to the database.",
        )

    def handle(self, *args, **options):
        xlsx_path = Path(options["xlsx"])
        dry_run: bool = options["dry_run"]

        if not xlsx_path.exists():
            self.stderr.write(self.style.ERROR(f"File not found: {xlsx_path}"))
            return

        self.stdout.write(f"Reading: {xlsx_path}")
        records = parse_yellow_rows(xlsx_path)
        self.stdout.write(self.style.SUCCESS(f"  → {len(records)} yellow-highlighted item row(s)"))

        stats = {
            "equipment_created": 0,
            "equipment_updated": 0,
            "fleet_created": 0,
            "fleet_updated": 0,
            "skipped_unknown": 0,
            "skipped_zero_qty": 0,
            "errors": 0,
        }

        if dry_run:
            for rec in records:
                meta = resolve_equip_meta(rec["item_name"])
                fleet = FLEET_ITEM_MAP.get(rec["item_name"])
                if fleet:
                    self.stdout.write(
                        f"  FLEET {rec['item_name']!r}: "
                        f"{rec['total']} total, {rec['functional']} functional",
                    )
                elif meta:
                    self.stdout.write(
                        f"  EQUIP {meta[0]!r}: "
                        f"{rec['total']} total, {rec['functional']} functional",
                    )
                else:
                    self.stdout.write(
                        self.style.WARNING(f"  SKIP  unknown: {rec['item_name']!r}"),
                    )
            self.stdout.write(self.style.WARNING("\nDRY RUN — no database writes."))
            return

        unit, _ = Unit.objects.get_or_create(
            name=HQ_UNIT_NAME,
            defaults={"slug": slugify(HQ_UNIT_NAME)},
        )
        unit_prefix = unit.slug.upper()

        for rec in records:
            item_name = rec["item_name"]
            total = rec["total"]
            functional = min(rec["functional"], total)

            if total <= 0:
                stats["skipped_zero_qty"] += 1
                continue

            fleet_type = FLEET_ITEM_MAP.get(item_name)
            if fleet_type is not None:
                self._import_fleet_vehicles(
                    unit=unit,
                    unit_prefix=unit_prefix,
                    item_name=item_name,
                    fleet_type=fleet_type,
                    total=total,
                    functional=functional,
                    stats=stats,
                )
                continue

            meta = resolve_equip_meta(item_name)
            if meta is None:
                self.stdout.write(
                    self.style.WARNING(f"  SKIP unknown equipment name: {item_name!r}"),
                )
                stats["skipped_unknown"] += 1
                continue

            canonical_name, equip_code, category = meta
            equip_type = ensure_equipment_type(canonical_name, category)
            non_functional_count = total - functional
            notes = rec["remarks"] or ""

            for sl in range(1, total + 1):
                is_functional = sl > non_functional_count
                status = EquipmentStatus.FUNCTIONAL if is_functional else EquipmentStatus.REPAIR
                unique_id = f"{unit_prefix}-{equip_code}-{sl:03d}"
                # First due before any real log: baseline 1 July 2026 + periodicity.
                # Only applied on create so re-imports do not overwrite later logs'
                # computed next_due_date.
                first_due = first_maintenance_due_date(
                    equip_type.scheduled_maintenance_periodicity,
                )

                try:
                    _, was_created = Equipment.objects.update_or_create(
                        unique_id=unique_id,
                        defaults={
                            "unit": unit,
                            "name": canonical_name,
                            "equipment_type": equip_type,
                            "category": category,
                            "quantity": 1,
                            "status": status,
                            "is_functional": is_functional,
                            "notes": notes,
                        },
                        create_defaults={
                            "unit": unit,
                            "name": canonical_name,
                            "equipment_type": equip_type,
                            "category": category,
                            "quantity": 1,
                            "status": status,
                            "is_functional": is_functional,
                            "notes": notes,
                            "next_due_date": first_due,
                            "last_check_date": None,
                        },
                    )
                    if was_created:
                        stats["equipment_created"] += 1
                    else:
                        stats["equipment_updated"] += 1
                except Exception as exc:
                    stats["errors"] += 1
                    self.stderr.write(
                        self.style.WARNING(f"  Error ({unique_id}): {exc}"),
                    )

        self.stdout.write("\n" + "─" * 50)
        for key, val in stats.items():
            self.stdout.write(f"  {key}: {val}")
        self.stdout.write("─" * 50)
        self.stdout.write(self.style.SUCCESS("Done."))

    def _import_fleet_vehicles(
        self,
        *,
        unit: Unit,
        unit_prefix: str,
        item_name: str,
        fleet_type: str,
        total: int,
        functional: int,
        stats: dict,
    ) -> None:
        """
        Create CDRV fleet rows using synthetic registration numbers.

        The Kolkata register does not list plate numbers; we assign stable
        placeholders ``{UNIT_PREFIX}-{BIG|MINI}-CDRV-{nnn}``.
        """
        kind = "BIG" if fleet_type == VehicleType.BIG_CDRV else "MINI"
        non_functional_count = total - functional

        for sl in range(1, total + 1):
            is_functional = sl > non_functional_count
            # registration_no max_length=20 — keep placeholders short.
            reg_no = f"HQ-{kind}-CDRV-{sl:03d}"
            status = VehicleStatus.AVAILABLE if is_functional else VehicleStatus.MAINTENANCE

            try:
                _, was_created = Vehicle.objects.update_or_create(
                    registration_no=reg_no,
                    defaults={
                        "unit": unit,
                        "vehicle_type": fleet_type,
                        "status": status,
                        "notes": f"Imported from Kolkata modern equipment register ({item_name}).",
                    },
                )
                if was_created:
                    stats["fleet_created"] += 1
                else:
                    stats["fleet_updated"] += 1
            except Exception as exc:
                stats["errors"] += 1
                self.stderr.write(
                    self.style.WARNING(f"  Fleet error ({reg_no}): {exc}"),
                )
