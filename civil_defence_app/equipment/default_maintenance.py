"""
Default maintenance schedule for equipment that has never been inspected.

Business rules
--------------
• An Equipment row with **no** EquipmentMaintenanceLog rows is in the default
  starting state: fit / OK to use (unless the register already marked it
  non-functional for other reasons).
• Missing logs must **not** be treated as "maintenance overdue".
• The first ``next_due_date`` is:
      1 July 2026  +  EquipmentType.scheduled_maintenance_periodicity months
• ``last_check_date`` stays empty until a real maintenance log is saved.

This module is shared by the data migration, management command, create view,
and import/seed paths so the formula stays in one place.
"""

from __future__ import annotations

import datetime

from django.db.models import Exists
from django.db.models import OuterRef

from civil_defence_app.equipment.models import Equipment
from civil_defence_app.equipment.models import EquipmentMaintenanceLog
from civil_defence_app.equipment.models import EquipmentStatus
from civil_defence_app.equipment.models import add_months
from civil_defence_app.equipment.models import first_maintenance_due_date


def next_due_for_equipment(
    *,
    periodicity_months: int,
    last_check_date: datetime.date | None,
) -> datetime.date:
    """
    Compute the correct next_due_date for one equipment item given a periodicity.

    • Never inspected (no last_check_date): 1 July 2026 + periodicity
    • After a real inspection: last_check_date + periodicity
    """
    if last_check_date is None:
        return first_maintenance_due_date(periodicity_months)
    return add_months(last_check_date, periodicity_months)


def recalculate_next_due_dates_for_type(
    equipment_type,
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """
    Recompute ``next_due_date`` for every Equipment instance of this type.

    Call this whenever ``scheduled_maintenance_periodicity`` changes on the
    EquipmentType. Overdue views read the denormalised ``Equipment.next_due_date``
    column — they do not join periodicity live — so without this step a type
    edit in Admin would leave stale due dates (e.g. Circular Saw still showing
    1 Aug after switching from 1 month to 3 months).
    """
    periodicity = equipment_type.scheduled_maintenance_periodicity
    qs = Equipment.objects.filter(equipment_type=equipment_type).order_by("pk")

    updated = 0
    skipped_unchanged = 0

    for equip in qs.iterator():
        new_due = next_due_for_equipment(
            periodicity_months=periodicity,
            last_check_date=equip.last_check_date,
        )
        if equip.next_due_date == new_due:
            skipped_unchanged += 1
            continue

        if dry_run:
            updated += 1
            continue

        equip.next_due_date = new_due
        equip.save(update_fields=["next_due_date"])
        updated += 1

    return {
        "updated": updated,
        "skipped_unchanged": skipped_unchanged,
        "dry_run": int(dry_run),
    }


def backfill_first_next_due_for_unlogged(
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """
    For every Equipment row that has zero maintenance logs and a linked type,
    set ``next_due_date`` to the programme baseline + periodicity.

    Also aligns functional no-log items to status OK. Does **not** flip
    ``is_functional=False`` items to True (register-known unfit stays unfit).
    Does **not** create maintenance logs or set ``last_check_date``.

    Returns a small stats dict: updated, skipped_no_type, skipped_has_logs,
    dry_run_would_update.
    """
    # Correlated EXISTS: keep only rows that truly have no log entries yet.
    has_log = EquipmentMaintenanceLog.objects.filter(equipment_id=OuterRef("pk"))
    target_qs = (
        Equipment.objects.filter(~Exists(has_log), equipment_type__isnull=False)
        .select_related("equipment_type")
        .order_by("pk")
    )

    updated = 0
    skipped_unchanged = 0

    for equip in target_qs.iterator():
        periodicity = equip.equipment_type.scheduled_maintenance_periodicity
        new_due = first_maintenance_due_date(periodicity)

        # Functional / OK default for the no-log starting state.
        # Leave known non-functional register rows alone.
        update_fields: list[str] = []
        if equip.next_due_date != new_due:
            equip.next_due_date = new_due
            update_fields.append("next_due_date")

        if equip.is_functional and equip.status != EquipmentStatus.FUNCTIONAL:
            equip.status = EquipmentStatus.FUNCTIONAL
            update_fields.append("status")

        if not update_fields:
            skipped_unchanged += 1
            continue

        if dry_run:
            updated += 1
            continue

        equip.save(update_fields=update_fields)
        updated += 1

    return {
        "updated": updated,
        "skipped_unchanged": skipped_unchanged,
        "dry_run": int(dry_run),
    }


def default_next_due_for_type(periodicity_months: int) -> datetime.date:
    """Thin wrapper so callers outside models.py share one name."""
    return first_maintenance_due_date(periodicity_months)
