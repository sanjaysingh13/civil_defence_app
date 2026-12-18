"""
Backfill one open-ended duty period per existing IncidentAssignment.

start_date uses the incident start_time date when present, otherwise
assigned_at. end_date stays null so short incidents keep "until closed"
behaviour.
"""

from __future__ import annotations

from django.db import migrations
from django.utils import timezone


def _local_date(dt):
    if dt is None:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return timezone.localtime(dt).date()


def backfill_periods(apps, schema_editor):
    IncidentAssignment = apps.get_model("incidents", "IncidentAssignment")
    IncidentAssignmentPeriod = apps.get_model("incidents", "IncidentAssignmentPeriod")

    periods = []
    for assignment in IncidentAssignment.objects.select_related("incident").iterator():
        if IncidentAssignmentPeriod.objects.filter(assignment_id=assignment.pk).exists():
            continue
        incident = assignment.incident
        start = _local_date(incident.start_time) or _local_date(assignment.assigned_at)
        if start is None:
            start = timezone.localdate()
        periods.append(
            IncidentAssignmentPeriod(
                assignment_id=assignment.pk,
                start_date=start,
                end_date=None,
            ),
        )
        if len(periods) >= 500:
            IncidentAssignmentPeriod.objects.bulk_create(periods)
            periods = []
    if periods:
        IncidentAssignmentPeriod.objects.bulk_create(periods)


def noop_reverse(apps, schema_editor):
    # Keep historical period rows if this migration is reversed; schema
    # reverse of 0007 drops the table anyway when rolled back further.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("incidents", "0007_assignment_duty_periods"),
    ]

    operations = [
        migrations.RunPython(backfill_periods, noop_reverse),
    ]
