"""
Bandobust models — simplified event deployment for manpower audit.

A BandobustDuty records a planned deployment (festival, fair, dignitary visit)
with a title, location, date range, volunteers, and optional equipment.
Unlike Incident, there are no photos, diary logs, final reports, or open/close
workflow. After create the record is locked for Unit In-Charge; Admin may
unlock to correct detailment.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _


class TimeStampedModel(models.Model):
    """
    Abstract base that stamps every row with created_at / updated_at.

    Django's auto_now_add writes the clock once on insert; auto_now refreshes
    updated_at on every subsequent save so auditors can see last edits.
    """

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class BandobustDuty(TimeStampedModel):
    """
    One Bandobust deployment owned by a Civil Defence unit.

    Number format mirrors incidents: {UNIT_SLUG}-{YEAR}-{NNN}, using the
    start_date year. ``is_locked`` defaults True so UIC detailment is frozen
    after create; Admin can unlock, edit, and re-lock.
    """

    bandobust_number = models.CharField(
        _("Bandobust Number"),
        max_length=40,
        unique=True,
        null=True,
        blank=True,
        help_text=_("Auto-generated: UNIT-YEAR-NNN (e.g. KOLKATA-2026-001)"),
    )

    unit = models.ForeignKey(
        "personnel.Unit",
        verbose_name=_("Owning Unit"),
        on_delete=models.PROTECT,
        related_name="bandobust_duties",
    )

    title = models.CharField(
        _("Title"),
        max_length=255,
        help_text=_(
            "Short label, e.g. 'Gangasagar temple duty at Sagar island'",
        ),
    )

    location_text = models.CharField(
        _("Location"),
        max_length=255,
        blank=True,
        default="",
        help_text=_("Place of deployment, e.g. Sagar Island, South 24 Parganas"),
    )

    start_date = models.DateField(_("Start Date"))
    end_date = models.DateField(_("End Date"))

    # Locked for UIC after create; Admin may unlock to correct volunteers /
    # equipment / dates, then re-lock.
    is_locked = models.BooleanField(
        _("Locked"),
        default=True,
        help_text=_(
            "When locked, only Admin may edit. UIC create always leaves the "
            "record locked.",
        ),
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Created By"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_bandobust_duties",
    )

    class Meta:
        verbose_name = _("Bandobust Duty")
        verbose_name_plural = _("Bandobust Duties")
        ordering = ["-start_date", "-created_at"]

    def clean(self) -> None:
        """Ensure end_date is not before start_date (inclusive ranges)."""
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError(
                {"end_date": _("End date cannot be before start date.")},
            )

    def __str__(self) -> str:
        num = self.bandobust_number or "—"
        return f"[{num}] {self.title}"

    @classmethod
    def generate_bandobust_number(cls, unit, reference_date=None) -> str:
        """
        Build the next available Bandobust number for *unit* in the given year.

        Same algorithm as Incident.generate_incident_number: prefix from unit
        slug + year, then count existing numbers with that prefix.
        """
        from django.utils import timezone

        year = (reference_date or timezone.localdate()).year
        prefix = f"{unit.slug.upper()}-{year}-"
        existing_count = cls.objects.filter(
            bandobust_number__startswith=prefix,
        ).count()
        serial = existing_count + 1
        return f"{prefix}{serial:03d}"

    def save(self, *args, **kwargs):
        """
        Auto-populate bandobust_number on first save when the unit is known.

        Uses start_date's year so a December–January span numbers under the
        year the deployment begins.
        """
        if not self.bandobust_number and self.unit_id:
            self.bandobust_number = self.generate_bandobust_number(
                self.unit,
                reference_date=self.start_date,
            )
        super().save(*args, **kwargs)


class BandobustAssignment(TimeStampedModel):
    """
    Volunteer detailed on a BandobustDuty.

    No per-assignment role — Bandobust is a manpower audit, not an operational
    incident with specialised roles. Unique (bandobust, volunteer).
    """

    bandobust = models.ForeignKey(
        BandobustDuty,
        verbose_name=_("Bandobust"),
        on_delete=models.CASCADE,
        related_name="assignments",
    )

    volunteer = models.ForeignKey(
        "personnel.Volunteer",
        verbose_name=_("Volunteer"),
        on_delete=models.PROTECT,
        related_name="bandobust_assignments",
    )

    assigned_at = models.DateTimeField(_("Assigned At"), auto_now_add=True)

    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Assigned By"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = _("Bandobust Assignment")
        verbose_name_plural = _("Bandobust Assignments")
        ordering = ["-assigned_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["bandobust", "volunteer"],
                name="unique_volunteer_per_bandobust",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.volunteer.name} → {self.bandobust.title}"
