"""
Unit detail dashboard aggregations.

Each helper takes a Unit (or unit pk) and returns plain Python structures that
the template / Chart.js can consume. Keeping queries here (not in the view)
makes them easy to unit-test without rendering HTML.

All metrics are scoped to **this unit only** (not managed descendants).
"""

from __future__ import annotations

from calendar import month_abbr
from datetime import date
from datetime import datetime
from datetime import time
from typing import Any

from django.db.models import Count
from django.db.models.functions import Coalesce
from django.db.models.functions import TruncMonth
from django.utils import timezone

from civil_defence_app.bandobust.models import BandobustDuty
from civil_defence_app.equipment.models import Equipment
from civil_defence_app.equipment.models import EquipmentCategory
from civil_defence_app.fleet.models import Vehicle
from civil_defence_app.fleet.models import VehicleStatus
from civil_defence_app.fleet.models import VehicleType
from civil_defence_app.incidents.models import Incident
from civil_defence_app.personnel.models import GenderChoice
from civil_defence_app.personnel.models import Soi
from civil_defence_app.personnel.models import Volunteer
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingInstance
from civil_defence_app.training.models import TrainingSoiAttendance
from civil_defence_app.units.models import Unit


def _month_window(months: int = 12) -> tuple[date, list[str]]:
    """
    Build the inclusive start date and ordered YYYY-MM labels for the last N months.

    Example: if today is 2026-08-12 and months=12, labels run from 2025-09 … 2026-08.
    Charts always include empty months as zeros so the X-axis stays stable.
    """
    # Use local "today" so month buckets match the Asia/Kolkata calendar day.
    today = timezone.localdate()
    # First day of the current month, then walk back (months - 1) months.
    year, month = today.year, today.month
    labels: list[str] = []
    for _ in range(months):
        labels.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    # labels were built newest→oldest; reverse to chronological order for charts.
    labels.reverse()
    # Start of the oldest month in the window (inclusive lower bound for filters).
    start_year, start_month = int(labels[0][:4]), int(labels[0][5:7])
    start = date(start_year, start_month, 1)
    return start, labels


def _label_display(ym: str) -> str:
    """Turn '2026-08' into a short chart label like 'Aug 26'."""
    year, month = int(ym[:4]), int(ym[5:7])
    return f"{month_abbr[month]} {year % 100:02d}"


def _fill_monthly(labels: list[str], raw: dict[str, int]) -> list[int]:
    """Map a {YYYY-MM: count} dict onto the fixed label list (missing → 0)."""
    return [int(raw.get(label, 0)) for label in labels]


def personnel_summary(unit: Unit) -> dict[str, Any]:
    """
    Active volunteer + SOI counts for the unit header cards.

    Gender split on volunteers is optional context for a small breakdown; SOIs
    are a single active total. Links to the filtered roster pages are built
    in the template from ``unit.pk``.
    """
    # Count active volunteers once, then break down by gender with a second
    # annotated query so we still get zero buckets for unused genders.
    active_volunteers = Volunteer.objects.filter(unit=unit, is_active=True)
    volunteer_total = active_volunteers.count()
    by_gender_rows = (
        active_volunteers.values("gender")
        .annotate(n=Count("id"))
        .order_by("gender")
    )
    # Build a stable dict keyed by GenderChoice so the template can loop labels.
    gender_counts = {choice.value: 0 for choice in GenderChoice}
    for row in by_gender_rows:
        gender_counts[row["gender"]] = row["n"]

    soi_total = Soi.objects.filter(unit=unit, is_active=True).count()

    return {
        "volunteer_total": volunteer_total,
        "volunteer_by_gender": [
            {
                "code": choice.value,
                "label": choice.label,
                "count": gender_counts[choice.value],
            }
            for choice in GenderChoice
        ],
        "soi_total": soi_total,
    }


def incidents_monthly(unit: Unit, months: int = 12) -> dict[str, Any]:
    """
    Last-N-months dual series: incident count + personnel deployed.

    Date bucket uses ``start_time`` when set, otherwise ``created_at`` (Coalesce),
    so undated-but-logged incidents still appear in the chart.

    Deployed personnel = volunteer assignments + SOI assignments linked to
    incidents that fall in that month bucket.
    """
    start, labels = _month_window(months)
    # Aware datetime at the start of the oldest month (timezone-aware for TruncMonth).
    start_dt = timezone.make_aware(datetime.combine(start, time.min))

    # Effective event timestamp: prefer operational start_time, else created_at.
    # Coalesce picks the first non-NULL expression per row.
    qs = (
        Incident.objects.filter(unit=unit)
        .annotate(event_at=Coalesce("start_time", "created_at"))
        .filter(event_at__gte=start_dt)
    )

    # Monthly incident counts.
    count_rows = (
        qs.annotate(month=TruncMonth("event_at"))
        .values("month")
        .annotate(n=Count("id"))
        .order_by("month")
    )
    count_map: dict[str, int] = {}
    for row in count_rows:
        m: datetime = row["month"]
        if m is None:
            continue
        # TruncMonth returns an aware datetime at month start in the active TZ.
        local = timezone.localtime(m) if timezone.is_aware(m) else m
        key = f"{local.year:04d}-{local.month:02d}"
        count_map[key] = row["n"]

    # Monthly deployed people: count assignment rows whose parent incident's
    # event_at falls in the month. Two separate aggregates then summed in Python
    # so volunteer vs SOI through-tables stay independent.
    vol_rows = (
        qs.annotate(month=TruncMonth("event_at"))
        .values("month")
        .annotate(n=Count("assignments", distinct=True))
        .order_by("month")
    )
    soi_rows = (
        qs.annotate(month=TruncMonth("event_at"))
        .values("month")
        .annotate(n=Count("soi_assignments", distinct=True))
        .order_by("month")
    )
    deployed_map: dict[str, int] = {label: 0 for label in labels}

    def _accumulate(rows):
        for row in rows:
            m = row["month"]
            if m is None:
                continue
            local = timezone.localtime(m) if timezone.is_aware(m) else m
            key = f"{local.year:04d}-{local.month:02d}"
            if key in deployed_map:
                deployed_map[key] += row["n"]

    _accumulate(vol_rows)
    _accumulate(soi_rows)

    return {
        "labels": labels,
        "labels_display": [_label_display(l) for l in labels],
        "incident_counts": _fill_monthly(labels, count_map),
        "personnel_deployed": [deployed_map[l] for l in labels],
        "total_incidents": sum(count_map.values()),
        "total_deployed": sum(deployed_map.values()),
    }


def equipment_by_category(unit: Unit) -> dict[str, Any]:
    """
    Category-wise equipment item counts for a horizontal / bar chart.

    Also returns functional vs non-functional totals for a small summary strip.
    """
    # Group equipment rows by their category choice value.
    rows = (
        Equipment.objects.filter(unit=unit)
        .values("category")
        .annotate(n=Count("id"))
        .order_by("category")
    )
    counts = {row["category"]: row["n"] for row in rows}
    # Emit every EquipmentCategory so the chart legend stays complete even when
    # a category has zero items in this unit.
    categories = []
    labels = []
    values = []
    for choice in EquipmentCategory:
        n = int(counts.get(choice.value, 0))
        categories.append({"code": choice.value, "label": str(choice.label), "count": n})
        labels.append(str(choice.label))
        values.append(n)

    functional = Equipment.objects.filter(unit=unit, is_functional=True).count()
    non_functional = Equipment.objects.filter(unit=unit, is_functional=False).count()
    total = functional + non_functional

    return {
        "categories": categories,
        "labels": labels,
        "counts": values,
        "total": total,
        "functional": functional,
        "non_functional": non_functional,
    }


def trainings_monthly(unit: Unit, months: int = 12) -> dict[str, Any]:
    """
    Last-N-months dual series: training instances organised + trainees.

    Trainees = volunteer attendances + SOI attendances for instances whose
    ``unit`` is this organising unit and whose ``start_date`` falls in the
    window. Instances without a start_date are excluded from the time chart
    (they cannot be bucketed reliably).
    """
    start, labels = _month_window(months)

    instances = TrainingInstance.objects.filter(
        unit=unit,
        start_date__isnull=False,
        start_date__gte=start,
    )

    # Monthly batch counts.
    count_rows = (
        instances.annotate(month=TruncMonth("start_date"))
        .values("month")
        .annotate(n=Count("id"))
        .order_by("month")
    )
    count_map: dict[str, int] = {}
    for row in count_rows:
        m = row["month"]
        if m is None:
            continue
        # TruncMonth on a DateField returns a date (or datetime depending on backend).
        if isinstance(m, datetime):
            key = f"{m.year:04d}-{m.month:02d}"
        else:
            key = f"{m.year:04d}-{m.month:02d}"
        count_map[key] = row["n"]

    # Trainee counts: attendance rows whose training_instance is in the window
    # for this organising unit. Aggregate by the instance's start month.
    vol_att = (
        TrainingAttendance.objects.filter(
            training_instance__unit=unit,
            training_instance__start_date__isnull=False,
            training_instance__start_date__gte=start,
        )
        .annotate(month=TruncMonth("training_instance__start_date"))
        .values("month")
        .annotate(n=Count("id"))
    )
    soi_att = (
        TrainingSoiAttendance.objects.filter(
            training_instance__unit=unit,
            training_instance__start_date__isnull=False,
            training_instance__start_date__gte=start,
        )
        .annotate(month=TruncMonth("training_instance__start_date"))
        .values("month")
        .annotate(n=Count("id"))
    )
    trainee_map: dict[str, int] = {label: 0 for label in labels}

    def _accumulate_att(rows):
        for row in rows:
            m = row["month"]
            if m is None:
                continue
            key = f"{m.year:04d}-{m.month:02d}"
            if key in trainee_map:
                trainee_map[key] += row["n"]

    _accumulate_att(vol_att)
    _accumulate_att(soi_att)

    return {
        "labels": labels,
        "labels_display": [_label_display(l) for l in labels],
        "instance_counts": _fill_monthly(labels, count_map),
        "trainee_counts": [trainee_map[l] for l in labels],
        "total_instances": sum(count_map.values()),
        "total_trainees": sum(trainee_map.values()),
    }


def vehicles_summary(unit: Unit) -> dict[str, Any]:
    """
    Vehicle counts broken down by type and by status for summary tables/charts.
    """
    by_type_rows = (
        Vehicle.objects.filter(unit=unit)
        .values("vehicle_type")
        .annotate(n=Count("id"))
        .order_by("vehicle_type")
    )
    type_counts = {row["vehicle_type"]: row["n"] for row in by_type_rows}
    # Emit every VehicleType so the chart legend stays complete (zeros allowed).
    by_type = [
        {
            "code": choice.value,
            "label": str(choice.label),
            "count": int(type_counts.get(choice.value, 0)),
        }
        for choice in VehicleType
    ]

    by_status_rows = (
        Vehicle.objects.filter(unit=unit)
        .values("status")
        .annotate(n=Count("id"))
        .order_by("status")
    )
    status_counts = {row["status"]: row["n"] for row in by_status_rows}
    by_status = [
        {
            "code": choice.value,
            "label": str(choice.label),
            "count": int(status_counts.get(choice.value, 0)),
        }
        for choice in VehicleStatus
    ]

    total = Vehicle.objects.filter(unit=unit).count()
    return {
        "total": total,
        "by_type": by_type,
        "by_status": by_status,
        "type_labels": [t["label"] for t in by_type],
        "type_counts": [t["count"] for t in by_type],
        "status_labels": [s["label"] for s in by_status],
        "status_counts": [s["count"] for s in by_status],
    }


def bandobust_monthly(unit: Unit, months: int = 12) -> dict[str, Any]:
    """
    Last-N-months dual series: bandobust duty count + personnel deployed.

    Deployed = BandobustAssignment count on duties whose start_date is in the
    month window for this owning unit.
    """
    start, labels = _month_window(months)

    duties = BandobustDuty.objects.filter(unit=unit, start_date__gte=start)

    count_rows = (
        duties.annotate(month=TruncMonth("start_date"))
        .values("month")
        .annotate(n=Count("id"))
        .order_by("month")
    )
    count_map: dict[str, int] = {}
    for row in count_rows:
        m = row["month"]
        if m is None:
            continue
        key = f"{m.year:04d}-{m.month:02d}"
        count_map[key] = row["n"]

    deployed_rows = (
        duties.annotate(month=TruncMonth("start_date"))
        .values("month")
        .annotate(n=Count("assignments", distinct=True))
        .order_by("month")
    )
    deployed_map: dict[str, int] = {}
    for row in deployed_rows:
        m = row["month"]
        if m is None:
            continue
        key = f"{m.year:04d}-{m.month:02d}"
        deployed_map[key] = row["n"]

    return {
        "labels": labels,
        "labels_display": [_label_display(l) for l in labels],
        "duty_counts": _fill_monthly(labels, count_map),
        "personnel_deployed": _fill_monthly(labels, deployed_map),
        "total_duties": sum(count_map.values()),
        "total_deployed": sum(deployed_map.values()),
    }


def build_unit_dashboard(unit: Unit) -> dict[str, Any]:
    """
    Assemble every dashboard section for ``UnitDetailView`` context.

    Returns a single nested dict so the view only needs one call, and tests
    can assert on keys without going through HTTP.
    """
    return {
        "personnel": personnel_summary(unit),
        "incidents": incidents_monthly(unit),
        "equipment": equipment_by_category(unit),
        "trainings": trainings_monthly(unit),
        "vehicles": vehicles_summary(unit),
        "bandobust": bandobust_monthly(unit),
    }
