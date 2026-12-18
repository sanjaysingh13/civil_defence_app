"""Retarget User.unit FK to units.Unit (state-only; column unchanged)."""

import django.db.models.deletion
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    dependencies = [
        ("units", "0001_initial"),
        ("users", "0003_user_name_parts_rank_telephone"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="user",
                    name="unit",
                    field=models.ForeignKey(
                        blank=True,
                        help_text=(
                            "The district unit this user manages / belongs to. "
                            "Required for Unit In-Charge accounts."
                        ),
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="user_accounts",
                        to="units.unit",
                        verbose_name="Assigned Unit",
                    ),
                ),
            ],
            database_operations=[],
        ),
    ]
