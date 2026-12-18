"""
Remove Unit from personnel migration state and retarget local FKs to units.Unit.

Database tables/columns are unchanged (Unit still uses db_table=personnel_unit).

Depends on every other app's AlterField-to-units migration so no remaining
migration state still points at personnel.Unit when we DeleteModel it.
"""

import django.db.models.deletion
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    dependencies = [
        ("units", "0001_initial"),
        ("personnel", "0014_volunteer_order_by_name"),
        ("users", "0004_alter_user_unit_to_units"),
        ("equipment", "0009_alter_equipment_unit_to_units"),
        ("fleet", "0003_alter_vehicle_unit_to_units"),
        ("incidents", "0006_alter_incident_unit_to_units"),
        ("bandobust", "0002_alter_bandobustduty_unit_to_units"),
        ("training", "0006_alter_unit_fks_to_units"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                # Retarget FKs before deleting the old model from state.
                migrations.AlterField(
                    model_name="volunteer",
                    name="unit",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="volunteers",
                        to="units.unit",
                        verbose_name="Unit",
                    ),
                ),
                migrations.AlterField(
                    model_name="soi",
                    name="unit",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="sois",
                        to="units.unit",
                        verbose_name="Unit",
                    ),
                ),
                migrations.AlterField(
                    model_name="officedutymonthsubmission",
                    name="unit",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="office_duty_month_submissions",
                        to="units.unit",
                        verbose_name="Unit",
                    ),
                ),
                migrations.DeleteModel(name="Unit"),
            ],
            database_operations=[],
        ),
    ]
