"""Retarget training Unit FKs to units.Unit (state-only)."""

import django.db.models.deletion
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    dependencies = [
        ("units", "0001_initial"),
        ("training", "0005_soi_dispatch_and_awareness"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="traininginstance",
                    name="unit",
                    field=models.ForeignKey(
                        blank=True,
                        help_text="Leave blank if inter-district",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="training_instances",
                        to="units.unit",
                        verbose_name="Organising Unit",
                    ),
                ),
                migrations.AlterField(
                    model_name="awarenessprogramme",
                    name="unit",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="awareness_programmes",
                        to="units.unit",
                        verbose_name="Unit",
                    ),
                ),
            ],
            database_operations=[],
        ),
    ]
