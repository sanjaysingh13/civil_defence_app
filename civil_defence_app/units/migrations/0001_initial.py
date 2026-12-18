"""
State-only move of Unit into the units app.

The physical table remains ``personnel_unit`` (see Unit.Meta.db_table).
This migration creates the units.Unit model in Django's migration state
without issuing CREATE TABLE.

Dependencies intentionally include the latest *pre-retarget* migration of
every app that historically FK'd ``personnel.Unit``, so those CreateModel
operations still resolve before personnel deletes Unit from state.
"""

import django.db.models.deletion
from django.db import migrations
from django.db import models


def forwards_contenttypes(apps, schema_editor):
    """
    Point django_content_type (and related auth_permission) at units.unit.

    Admin and permissions use ContentType(app_label, model). After the model
    moves, we must retarget the existing row instead of creating a duplicate.
    """
    ContentType = apps.get_model("contenttypes", "ContentType")
    # Prefer updating the historical personnel.unit row in place.
    old = ContentType.objects.filter(app_label="personnel", model="unit").first()
    new = ContentType.objects.filter(app_label="units", model="unit").first()
    if old and new and old.pk != new.pk:
        # Permissions / logs may already point at ``new`` if Django auto-created
        # it on migrate; consolidate onto ``old`` then retarget labels, or
        # delete the empty new and rename old.
        Permission = apps.get_model("auth", "Permission")
        Permission.objects.filter(content_type_id=new.pk).update(
            content_type_id=old.pk,
        )
        new.delete()
        old.app_label = "units"
        old.save(update_fields=["app_label"])
    elif old and not new:
        old.app_label = "units"
        old.save(update_fields=["app_label"])


def backwards_contenttypes(apps, schema_editor):
    """Restore content type app_label to personnel for reverse migrations."""
    ContentType = apps.get_model("contenttypes", "ContentType")
    ct = ContentType.objects.filter(app_label="units", model="unit").first()
    if ct:
        ct.app_label = "personnel"
        ct.save(update_fields=["app_label"])


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        # Unit historically lived in personnel; ensure that table/state exists.
        ("personnel", "0014_volunteer_order_by_name"),
        # Force every app that still CreateModel/AlterField against
        # personnel.Unit to finish those migrations before we introduce the
        # duplicate units.Unit state (and before personnel DeleteModel).
        ("users", "0003_user_name_parts_rank_telephone"),
        ("equipment", "0008_bandobust_initial"),
        ("fleet", "0002_vehicletype_cdrv"),
        ("incidents", "0005_showcase"),
        ("bandobust", "0001_bandobust_initial"),
        ("training", "0005_soi_dispatch_and_awareness"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="Unit",
                    fields=[
                        (
                            "id",
                            models.BigAutoField(
                                auto_created=True,
                                primary_key=True,
                                serialize=False,
                                verbose_name="ID",
                            ),
                        ),
                        ("created_at", models.DateTimeField(auto_now_add=True)),
                        ("updated_at", models.DateTimeField(auto_now=True)),
                        (
                            "name",
                            models.CharField(
                                help_text="Official district / unit name (e.g. ALIPURDUAR)",
                                max_length=120,
                                unique=True,
                                verbose_name="Unit Name",
                            ),
                        ),
                        (
                            "slug",
                            models.SlugField(
                                help_text="Auto-generated URL-safe identifier (e.g. alipurduar)",
                                max_length=60,
                                unique=True,
                                verbose_name="Slug",
                            ),
                        ),
                        (
                            "description",
                            models.TextField(
                                blank=True,
                                default="",
                                verbose_name="Description",
                            ),
                        ),
                        (
                            "parent",
                            models.ForeignKey(
                                blank=True,
                                help_text=(
                                    "Optional parent. A Unit In-Charge of the parent may use "
                                    "resources from this unit and its descendants."
                                ),
                                null=True,
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="children",
                                to="units.unit",
                                verbose_name="Parent unit",
                            ),
                        ),
                    ],
                    options={
                        "verbose_name": "Unit",
                        "verbose_name_plural": "Units",
                        "db_table": "personnel_unit",
                        "ordering": ["name"],
                    },
                ),
            ],
            database_operations=[],
        ),
        migrations.RunPython(forwards_contenttypes, backwards_contenttypes),
    ]
