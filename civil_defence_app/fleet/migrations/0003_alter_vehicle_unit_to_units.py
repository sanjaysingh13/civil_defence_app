"""Retarget Vehicle.unit FK to units.Unit (state-only)."""

import django.db.models.deletion
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    dependencies = [
        ("units", "0001_initial"),
        ("fleet", "0002_vehicletype_cdrv"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="vehicle",
                    name="unit",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="vehicles",
                        to="units.unit",
                        verbose_name="Assigned Unit",
                    ),
                ),
            ],
            database_operations=[],
        ),
    ]
