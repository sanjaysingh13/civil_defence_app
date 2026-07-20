"""
Tests for ``import_kolkata_modern_equipment`` management command.
"""

from __future__ import annotations

import pytest
from django.core.management import call_command
from openpyxl import Workbook
from openpyxl.styles import PatternFill

from civil_defence_app.equipment.management.commands.import_kolkata_modern_equipment import (
    parse_yellow_rows,
    resolve_equip_meta,
)
from civil_defence_app.equipment.models import Equipment
from civil_defence_app.fleet.models import Vehicle
from civil_defence_app.incidents.tests.factories import UnitFactory

YELLOW = PatternFill(fill_type="solid", fgColor="FFFFFF00")


def _write_fixture_xlsx(path, rows: list[dict]) -> None:
    """Build a minimal Kolkata-format sheet with yellow fills on data rows."""
    wb = Workbook()
    ws = wb.active
    ws["A1"] = "List of Modern Rescue Equipment"
    ws["A2"] = "Name of District : KOLKATA  (Headquarter)"
    ws["B6"] = "Sl. No."
    ws["C6"] = "Name of Items"
    ws["D6"] = "Total"
    ws["E6"] = "Functional"
    ws["F6"] = "Remarks"

    for i, row in enumerate(rows, start=7):
        ws.cell(row=i, column=2, value=row["sl"])
        ws.cell(row=i, column=3, value=row["name"])
        ws.cell(row=i, column=4, value=row["total"])
        ws.cell(row=i, column=5, value=row["functional"])
        if row.get("yellow"):
            for col in range(1, 7):
                ws.cell(row=i, column=col).fill = YELLOW

    wb.save(path)


def test_resolve_equip_meta_aliases() -> None:
    assert resolve_equip_meta("Mitton Gloves (Pair)")[0] == "Mitton Gloves"
    assert resolve_equip_meta("Gri-Gri")[0] == "Gri-Gri"


def test_parse_yellow_rows_only(tmp_path) -> None:
    xlsx = tmp_path / "kolkata.xlsx"
    _write_fixture_xlsx(
        xlsx,
        [
            {"sl": 1, "name": "Circular Saw", "total": 2, "functional": 1, "yellow": True},
            {"sl": 2, "name": "Fire Axe", "total": 3, "functional": 3, "yellow": False},
        ],
    )
    records = parse_yellow_rows(xlsx)
    assert len(records) == 1
    assert records[0]["item_name"] == "Circular Saw"


@pytest.mark.django_db
def test_import_yellow_equipment_to_hq_unit(tmp_path) -> None:
    UnitFactory.create(name="HQ-Unit, Kolkata", slug="hq-unit-kolkata")
    xlsx = tmp_path / "kolkata.xlsx"
    _write_fixture_xlsx(
        xlsx,
        [
            {"sl": 5, "name": "Circular Saw", "total": 3, "functional": 1, "yellow": True},
        ],
    )

    call_command("import_kolkata_modern_equipment", "--xlsx", str(xlsx))

    assert Equipment.objects.filter(
        unit__name="HQ-Unit, Kolkata",
        equipment_type__name="Circular Saw",
    ).count() == 3
    functional = Equipment.objects.filter(
        unit__name="HQ-Unit, Kolkata",
        equipment_type__name="Circular Saw",
        is_functional=True,
    ).count()
    assert functional == 1


@pytest.mark.django_db
def test_dry_run_no_writes(tmp_path) -> None:
    UnitFactory.create(name="HQ-Unit, Kolkata", slug="hq-unit-kolkata")
    before = Equipment.objects.count()
    xlsx = tmp_path / "kolkata.xlsx"
    _write_fixture_xlsx(
        xlsx,
        [{"sl": 1, "name": "Knee Pad", "total": 2, "functional": 2, "yellow": True}],
    )

    call_command("import_kolkata_modern_equipment", "--xlsx", str(xlsx), "--dry-run")

    assert Equipment.objects.count() == before


@pytest.mark.django_db
def test_fleet_import_when_cdrv_yellow(tmp_path) -> None:
    UnitFactory.create(name="HQ-Unit, Kolkata", slug="hq-unit-kolkata")
    xlsx = tmp_path / "kolkata.xlsx"
    _write_fixture_xlsx(
        xlsx,
        [
            {
                "sl": 61,
                "name": "Civil Defence Rescue Vehicle (Mini)",
                "total": 2,
                "functional": 2,
                "yellow": True,
            },
        ],
    )

    call_command("import_kolkata_modern_equipment", "--xlsx", str(xlsx))

    assert Vehicle.objects.filter(unit__name="HQ-Unit, Kolkata").count() == 2
    assert Vehicle.objects.filter(vehicle_type="MINI_CDRV").count() == 2
