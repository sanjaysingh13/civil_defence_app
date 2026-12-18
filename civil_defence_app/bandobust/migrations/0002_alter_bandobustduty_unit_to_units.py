"""Retarget BandobustDuty.unit FK to units.Unit (state-only)."""

import django.db.models.deletion
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    dependencies = [
        ("units", "0001_initial"),
        ("bandobust", "0001_bandobust_initial"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="bandobustduty",
                    name="unit",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="bandobust_duties",
                        to="units.unit",
                        verbose_name="Owning Unit",
                    ),
                ),
            ],
            database_operations=[],
        ),
    ]
