"""
Tests for the default first-maintenance schedule (no logs → OK, not overdue).

Rules under test:
  • first_maintenance_due_date(periodicity) = 1 July 2026 + N months
  • backfill sets next_due_date for unlogged typed equipment
  • items that already have logs are left alone
  • last_check_date stays null during backfill
"""

from __future__ import annotations

import datetime

import pytest

from civil_defence_app.equipment.default_maintenance import (
    backfill_first_next_due_for_unlogged,
)
from civil_defence_app.equipment.default_maintenance import (
    recalculate_next_due_dates_for_type,
)
from civil_defence_app.equipment.models import EquipmentMaintenanceLog
from civil_defence_app.equipment.models import EquipmentStatus
from civil_defence_app.equipment.models import EquipmentType
from civil_defence_app.equipment.models import INITIAL_MAINTENANCE_BASELINE
from civil_defence_app.equipment.models import first_maintenance_due_date
from civil_defence_app.incidents.tests.factories import EquipmentFactory
from civil_defence_app.incidents.tests.factories import UnitFactory

pytestmark = pytest.mark.django_db


def _make_type(*, name: str, periodicity: int) -> EquipmentType:
    return EquipmentType.objects.create(
        name=name,
        scheduled_maintenance_periodicity=periodicity,
    )


class TestFirstMaintenanceDueDate:
    def test_baseline_is_1_july_2026(self):
        assert INITIAL_MAINTENANCE_BASELINE == datetime.date(2026, 7, 1)

    def test_monthly_periodicity(self):
        assert first_maintenance_due_date(1) == datetime.date(2026, 8, 1)

    def test_quarterly_periodicity(self):
        assert first_maintenance_due_date(3) == datetime.date(2026, 10, 1)

    def test_six_month_periodicity(self):
        assert first_maintenance_due_date(6) == datetime.date(2027, 1, 1)


class TestBackfillFirstNextDue:
    def test_sets_next_due_and_leaves_last_check_null(self):
        unit = UnitFactory.create()
        et = _make_type(name="Backfill Rope", periodicity=3)
        equip = EquipmentFactory.create(
            unit=unit,
            equipment_type=et,
            is_functional=True,
            status=EquipmentStatus.FUNCTIONAL,
            last_check_date=None,
            next_due_date=None,
        )

        stats = backfill_first_next_due_for_unlogged(dry_run=False)
        equip.refresh_from_db()

        assert stats["updated"] >= 1
        assert equip.next_due_date == datetime.date(2026, 10, 1)
        assert equip.last_check_date is None
        assert equip.status == EquipmentStatus.FUNCTIONAL
        assert equip.maintenance_logs.count() == 0

    def test_skips_equipment_that_already_has_a_log(self):
        unit = UnitFactory.create()
        et = _make_type(name="Logged Harness", periodicity=1)
        equip = EquipmentFactory.create(
            unit=unit,
            equipment_type=et,
            next_due_date=datetime.date(2026, 9, 15),
        )
        EquipmentMaintenanceLog.objects.create(
            equipment=equip,
            check_date=datetime.date(2026, 8, 15),
            is_fit=True,
        )

        backfill_first_next_due_for_unlogged(dry_run=False)
        equip.refresh_from_db()

        # Must keep the log-derived schedule, not overwrite with baseline+1.
        assert equip.next_due_date == datetime.date(2026, 9, 15)

    def test_aligns_functional_status_to_ok(self):
        unit = UnitFactory.create()
        et = _make_type(name="Status Align Type", periodicity=1)
        equip = EquipmentFactory.create(
            unit=unit,
            equipment_type=et,
            is_functional=True,
            status=EquipmentStatus.REPAIR,
            next_due_date=None,
        )

        backfill_first_next_due_for_unlogged(dry_run=False)
        equip.refresh_from_db()

        assert equip.status == EquipmentStatus.FUNCTIONAL
        assert equip.next_due_date == datetime.date(2026, 8, 1)

    def test_does_not_flip_non_functional_to_ok(self):
        unit = UnitFactory.create()
        et = _make_type(name="Broken Type", periodicity=1)
        equip = EquipmentFactory.create(
            unit=unit,
            equipment_type=et,
            is_functional=False,
            status=EquipmentStatus.REPAIR,
            next_due_date=None,
        )

        backfill_first_next_due_for_unlogged(dry_run=False)
        equip.refresh_from_db()

        assert equip.is_functional is False
        assert equip.status == EquipmentStatus.REPAIR
        assert equip.next_due_date == datetime.date(2026, 8, 1)


class TestRecalculateNextDueForType:
    def test_unlogged_items_use_new_periodicity_from_baseline(self):
        """
        Changing type periodicity from 1→3 months must move next_due from
        1 Aug 2026 to 1 Oct 2026 for never-inspected items.
        """
        unit = UnitFactory.create()
        et = _make_type(name="Circular Saw Recalc", periodicity=1)
        equip = EquipmentFactory.create(
            unit=unit,
            equipment_type=et,
            last_check_date=None,
            next_due_date=datetime.date(2026, 8, 1),
        )

        et.scheduled_maintenance_periodicity = 3
        et.save(update_fields=["scheduled_maintenance_periodicity"])

        stats = recalculate_next_due_dates_for_type(et)
        equip.refresh_from_db()

        assert stats["updated"] == 1
        assert equip.next_due_date == datetime.date(2026, 10, 1)
        assert equip.last_check_date is None

    def test_logged_items_use_last_check_plus_new_periodicity(self):
        unit = UnitFactory.create()
        et = _make_type(name="Logged Recalc Type", periodicity=1)
        equip = EquipmentFactory.create(
            unit=unit,
            equipment_type=et,
            last_check_date=datetime.date(2026, 4, 6),
            next_due_date=datetime.date(2026, 5, 6),
        )

        et.scheduled_maintenance_periodicity = 3
        et.save(update_fields=["scheduled_maintenance_periodicity"])

        recalculate_next_due_dates_for_type(et)
        equip.refresh_from_db()

        assert equip.next_due_date == datetime.date(2026, 7, 6)
