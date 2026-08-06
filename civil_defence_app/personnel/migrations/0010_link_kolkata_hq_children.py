"""Link Kolkata CSA/NSA/SSA under ``Kolkata, HQ`` when those units exist.

This is a data-only migration. It does not create units — if ``Kolkata, HQ``
or any child name is missing from the database, that row is skipped so a
partial seed still migrates cleanly.
"""

from django.db import migrations

# Official unit names used in production seed data / MHA mappings.
KOLKATA_HQ_NAME = "Kolkata, HQ"
KOLKATA_CHILD_NAMES = (
    "KOLKATA (CSA)",
    "KOLKATA (NSA)",
    "KOLKATA (SSA)",
)


def link_kolkata_children(apps, schema_editor):
    """
    Set ``parent`` on each Kolkata subunit to the HQ unit.

    Uses historical models from ``apps.get_model`` so the migration stays
    valid even if the live Unit model gains more fields later.
    """
    Unit = apps.get_model("personnel", "Unit")
    try:
        hq = Unit.objects.get(name=KOLKATA_HQ_NAME)
    except Unit.DoesNotExist:
        return
    Unit.objects.filter(name__in=KOLKATA_CHILD_NAMES).update(parent_id=hq.pk)


def unlink_kolkata_children(apps, schema_editor):
    """Reverse: clear parent on the three Kolkata subunits only."""
    Unit = apps.get_model("personnel", "Unit")
    Unit.objects.filter(name__in=KOLKATA_CHILD_NAMES).update(parent_id=None)


class Migration(migrations.Migration):

    dependencies = [
        ("personnel", "0009_unit_parent"),
    ]

    operations = [
        migrations.RunPython(link_kolkata_children, unlink_kolkata_children),
    ]
