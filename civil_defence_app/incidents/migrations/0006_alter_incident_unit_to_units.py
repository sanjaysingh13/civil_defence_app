"""Retarget Incident.unit FK to units.Unit (state-only)."""

import django.db.models.deletion
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    dependencies = [
        ("units", "0001_initial"),
        ("incidents", "0005_showcase"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="incident",
                    name="unit",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="incidents",
                        to="units.unit",
                        verbose_name="Handling Unit",
                    ),
                ),
            ],
            database_operations=[],
        ),
    ]
