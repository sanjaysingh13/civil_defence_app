"""Enforce Aadhaar as exactly 12 digits (or blank).

Order of operations matters:

1. ``normalize_aadhaar_values`` runs *before* the column shrinks to
   ``max_length=12`` and before the CHECK constraint is added.  That way
   spaced values like ``"4522 1011 5273"`` still fit in the old VARCHAR(30)
   while we rewrite them, and invalid values are cleared so the new CHECK
   does not fail on existing rows.

2. ``AlterField`` shortens the column and attaches the RegexValidator
   (forms / ``full_clean`` only).

3. ``AddConstraint`` adds a DB CHECK so bulk ``QuerySet.update`` cannot
   leave non-12-digit values in place.
"""

import re

import django.core.validators
from django.db import migrations, models


def normalize_aadhaar_values(apps, schema_editor):
    """
    Compress spaced-but-valid Aadhaar numbers; clear anything else non-empty.

    Uses the historical Volunteer model from ``apps.get_model`` so this
    function stays valid even if the live model gains more fields later.
    We do not call ``save()`` per row (slow on ~12k volunteers); instead we
    ``bulk_update`` in chunks.
    """
    # Historical model: only fields that existed at this migration point.
    Volunteer = apps.get_model("personnel", "Volunteer")

    # Collect rows that need a write so we can batch them.
    to_update = []

    # ``iterator`` streams rows without loading the whole table into memory.
    # ``chunk_size`` is how many rows Django fetches from the DB at a time.
    qs = Volunteer.objects.exclude(aadhar_no="").only("pk", "aadhar_no")
    for vol in qs.iterator(chunk_size=1000):
        raw = vol.aadhar_no or ""
        # Strip every non-digit (spaces, dashes, letters like "Not Found").
        digits = re.sub(r"\D", "", raw)

        if len(digits) == 12:
            # Already correct, or compressible (e.g. "4522 1011 5273").
            if digits == raw:
                continue
            vol.aadhar_no = digits
            to_update.append(vol)
        else:
            # Wrong length, pure text, or empty-after-strip → clear the field.
            # Volunteer rows themselves are kept; only the Aadhaar value goes.
            vol.aadhar_no = ""
            to_update.append(vol)

        # Flush every 500 updates to keep memory bounded.
        if len(to_update) >= 500:
            Volunteer.objects.bulk_update(to_update, ["aadhar_no"])
            to_update.clear()

    if to_update:
        Volunteer.objects.bulk_update(to_update, ["aadhar_no"])


def noop_reverse(apps, schema_editor):
    """
    Irreversible data cleanup: we cannot restore cleared / de-spaced values.

    Django still requires a reverse callable when using RunPython with
    elidable=False; a no-op reverse lets ``migrate`` go backwards for the
    schema steps that follow, while accepting that Aadhaar text is lost.
    """
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("personnel", "0010_link_kolkata_hq_children"),
    ]

    operations = [
        # ── 1. Clean existing rows while max_length is still 30 ─────────────
        migrations.RunPython(normalize_aadhaar_values, noop_reverse),
        # ── 2. Shrink column + attach model-layer RegexValidator ────────────
        migrations.AlterField(
            model_name="volunteer",
            name="aadhar_no",
            field=models.CharField(
                blank=True,
                default="",
                max_length=12,
                validators=[
                    django.core.validators.RegexValidator(
                        message="Enter exactly 12 digits (no spaces or dashes).",
                        regex=r"^\d{12}$",
                    ),
                ],
                verbose_name="Aadhaar Card No.",
            ),
        ),
        # ── 3. DB CHECK: empty string OR exactly twelve digits ──────────────
        migrations.AddConstraint(
            model_name="volunteer",
            constraint=models.CheckConstraint(
                condition=models.Q(("aadhar_no", ""), ("aadhar_no__regex", r"^\d{12}$"), _connector="OR"),
                name="volunteer_aadhar_no_12_digits_or_empty",
            ),
        ),
    ]
