"""
Data migration: first next_due_date for equipment with no maintenance logs.

Default starting state (no logs):
  • fit / OK — not treated as overdue merely because never inspected
  • next_due_date = 1 July 2026 + EquipmentType.scheduled_maintenance_periodicity
  • last_check_date left empty until a real log is recorded
"""

from django.db import migrations


def backfill_first_next_due(apps, schema_editor):
    # Import the shared helper so migration, management command, and create
    # path all use the same formula. Safe here because we only update fields
    # that already exist on Equipment (no schema change in this migration).
    from civil_defence_app.equipment.default_maintenance import (
        backfill_first_next_due_for_unlogged,
    )

    backfill_first_next_due_for_unlogged(dry_run=False)


def noop_reverse(apps, schema_editor):
    # We intentionally do not clear next_due_date on reverse: that would wipe
    # legitimate schedules. Deploy forward is the supported path.
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("equipment", "0006_move_maintainance_note_to_equipment_type"),
    ]

    operations = [
        migrations.RunPython(backfill_first_next_due, noop_reverse),
    ]
