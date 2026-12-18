"""
Incidents app models.

An Incident is any emergency event that a Civil Defence unit responds to —
floods, fires, building collapses, storms, cyclones, road accidents, etc.

The lifecycle of an incident in this system:
  1.  Incident is created (reported) with status OPEN.
  2.  Unit In-Charge diarises it and builds a response team:
        - assigns Volunteers (IncidentAssignment)
        - may note equipment and vehicles used (free-text for now; structured
          links via equipment/fleet apps can be added later)
  3.  Logs are added as the response progresses (IncidentLog).
  4.  After completion the Unit In-Charge writes a detailed report and closes
      the incident (status → CLOSED).

Media files (photos, videos) are handled by Django's FileField / ImageField
and stored under MEDIA_ROOT/incident_media/.
"""

from pathlib import PurePosixPath

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db import models
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

# ─────────────────────────────────────────────────────────────────────────────
# TIMESTAMP MIXIN
# ─────────────────────────────────────────────────────────────────────────────


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


# ─────────────────────────────────────────────────────────────────────────────
# CHOICES
# ─────────────────────────────────────────────────────────────────────────────


class IncidentType(models.TextChoices):
    FLOOD = "FLOOD", _("Flood")
    FIRE = "FIRE", _("Fire")
    COLLAPSE = "COLLAPSE", _("Building / Structure Collapse")
    STORM = "STORM", _("Storm / Cyclone")
    ACCIDENT = "ACCIDENT", _("Road / Rail Accident")
    DROUGHT = "DROUGHT", _("Drought")
    EPIDEMIC = "EPIDEMIC", _("Epidemic / Disease Outbreak")
    SEARCH = "SEARCH", _("Search & Rescue")
    OTHER = "OTHER", _("Other")


class IncidentStatus(models.TextChoices):
    PENDING = "PENDING", _("Pending Diary")
    OPEN = "OPEN", _("Open / Active Response")
    CLOSED = "CLOSED", _("Closed / Completed")


class IncidentAssignmentRole(models.TextChoices):
    """
    Fixed set of deployment roles for a volunteer on a specific incident.

    Add new roles here and run makemigrations if max_length must grow; the
    dispatch form and admin use these choices for validation and dropdowns.
    """

    SCUBA_DIVER = "SCUBA_DIVER", _("Scuba Diver")
    DRIVER = "DRIVER", _("Driver")
    FIREFIGHTER = "FIREFIGHTER", _("Fire-fighter")
    CUTTER = "CUTTER", _("Cutter")
    FIRST_AID = "FIRST_AID", _("First Aid")
    RESCUE = "RESCUE", _("Rescue")
    OTHER = "OTHER", _("Other")


class DeploymentBasis(models.TextChoices):
    """
    Why this volunteer is on the incident (wage implications).

    QRT — drawn from the unit's Quick Response Team; days are operational
    experience only (QRT wages already come from the monthly CSV).

    EXTRAORDINARY — force beyond available QRTs; period days count toward
    days served / wages in the volunteer service log.
    """

    QRT = "QRT", _("QRT")
    EXTRAORDINARY = "EXTRAORDINARY", _("Extraordinary")


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT
# ─────────────────────────────────────────────────────────────────────────────


class Incident(TimeStampedModel):
    """
    A single emergency incident managed by a Civil Defence unit.

    A Unit In-Charge creates and owns the incident record.  He then attaches
    Volunteers, writes log entries, and eventually closes the incident with a
    detailed report.

    Incident Number Format:  {UNIT_SLUG_UPPER}-{YEAR}-{NNN}
    Example:                 ALIPURDUAR-2026-003

    The number is auto-generated in the save() method the first time a new
    Incident is persisted to the database.  It is unique across the whole
    incidents table.
    """

    # ── Incident Number ───────────────────────────────────────────────────────
    # null=True so existing rows in the DB (if any) get NULL instead of
    # colliding on the unique constraint.  The save() override fills this in
    # automatically whenever a new incident is created.
    incident_number = models.CharField(
        _("Incident Number"),
        max_length=40,
        unique=True,
        null=True,
        blank=True,
        help_text=_("Auto-generated: UNIT-YEAR-NNN  (e.g. ALIPURDUAR-2026-003)"),
    )

    # The unit that is handling this incident.
    unit = models.ForeignKey(
        "units.Unit",
        verbose_name=_("Handling Unit"),
        on_delete=models.PROTECT,
        related_name="incidents",
    )

    title = models.CharField(
        _("Incident Title"),
        max_length=255,
        help_text=_(
            "Short descriptive title, e.g. 'Flash flood in Alipurduar Block I'"
        ),
    )

    incident_type = models.CharField(
        _("Incident Type"),
        max_length=12,
        choices=IncidentType,
        default=IncidentType.OTHER,
    )

    status = models.CharField(
        _("Status"),
        max_length=8,
        choices=IncidentStatus,
        default=IncidentStatus.OPEN,
    )

    # ── Location ──────────────────────────────────────────────────────────────

    location_text = models.CharField(
        _("Location Description"),
        max_length=500,
        blank=True,
        default="",
        help_text=_("Free-text: village, block, PS, landmark"),
    )

    # Optional GPS co-ordinates for future GIS integration.
    latitude = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True
    )
    longitude = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True
    )

    # ── Timeline ──────────────────────────────────────────────────────────────

    start_time = models.DateTimeField(_("Incident Start Time"), null=True, blank=True)
    end_time = models.DateTimeField(_("Incident End Time"), null=True, blank=True)

    # ── Report ────────────────────────────────────────────────────────────────

    description = models.TextField(
        _("Incident Description"),
        blank=True,
        default="",
        help_text=_("Full narrative: what happened, scope, damage assessment"),
    )

    # Detailed report filed after operations are complete.
    final_report = models.TextField(_("Final Incident Report"), blank=True, default="")

    # ── Ownership ─────────────────────────────────────────────────────────────

    # The user (Unit In-Charge or Admin) who reported this incident.
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Reported By"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reported_incidents",
    )

    class Meta:
        verbose_name = _("Incident")
        verbose_name_plural = _("Incidents")
        ordering = ["-start_time", "-created_at"]

    def __str__(self) -> str:
        num = self.incident_number or "—"
        return f"[{num}] {self.title}"

    # ── Auto-generate incident number on first save ───────────────────────────

    @classmethod
    def generate_incident_number(cls, unit, reference_time=None) -> str:
        """
        Build the next available incident number for *unit* in the given year.

        Algorithm:
          1. Use the reference_time's year (falls back to current year).
          2. Look at existing Incident rows whose incident_number starts with
             the prefix  "{UNIT_SLUG}-{YEAR}-".
          3. Parse the numeric suffix of each match and take the *maximum*
             serial (not the row count).  Gaps from deleted incidents must
             not cause us to re-issue a number that still exists.
          4. Return  "{UNIT_SLUG}-{YEAR}-{max_serial+1:03d}"

        Example:  ALIPURDUAR already has ALIPURDUAR-2026-001 and -003
                  (002 was deleted) → next call returns  "ALIPURDUAR-2026-004"
                  rather than colliding on 003 via count()+1.
        """
        # timezone.now() is imported lazily so this classmethod stays easy to
        # call from tests without requiring Django setup at import time for
        # this helper alone.
        from django.utils import timezone

        # Decide which calendar year the serial belongs to.  Dispatch forms may
        # back-date start_time; when they do, the number must use that year.
        year = (reference_time or timezone.now()).year
        prefix = f"{unit.slug.upper()}-{year}-"

        # Fetch only the incident_number strings for this unit+year prefix.
        # We intentionally do NOT use .count(): if any earlier serial was
        # deleted, count+1 can land on a number that still exists.
        existing_numbers = cls.objects.filter(
            incident_number__startswith=prefix,
        ).values_list("incident_number", flat=True)

        # Walk every matching number and keep the highest numeric suffix.
        # "MALDA-2026-017".rsplit("-", 1) → ["MALDA-2026", "017"].
        # Non-numeric suffixes are ignored so a bad historical value cannot
        # crash number allocation for the whole unit.
        max_serial = 0
        for number in existing_numbers:
            suffix = number.rsplit("-", 1)[-1]
            if suffix.isdigit():
                max_serial = max(max_serial, int(suffix))

        # Next free serial is always one past the highest seen so far.
        return f"{prefix}{max_serial + 1:03d}"

    def save(self, *args, **kwargs):
        """
        Override Django's default save() to auto-populate incident_number
        the first time a new Incident is written to the database.

        Allocation is serialized per unit with select_for_update, and we
        retry a few times on UniqueViolation so a rare race (e.g. two first
        incidents for an empty unit) still converges on distinct numbers.
        """
        # Already numbered (updates) or missing unit: nothing to allocate —
        # fall through to the normal Django save path.
        if self.incident_number or not self.unit_id:
            super().save(*args, **kwargs)
            return

        # A handful of attempts covers concurrent first-inserts that both see
        # max_serial=0 before either row exists to lock against via numbers.
        max_attempts = 5
        for attempt in range(max_attempts):
            try:
                # Nested atomic() becomes a SAVEPOINT when the caller (e.g.
                # IncidentDispatchView) already opened transaction.atomic().
                # That way an IntegrityError only rolls back this attempt and
                # does not poison the outer transaction.
                with transaction.atomic():
                    # Lock the Unit row until this transaction commits so two
                    # concurrent dispatches for the same unit cannot both read
                    # the same max serial and insert the same next number.
                    self.unit.__class__.objects.select_for_update().filter(
                        pk=self.unit_id,
                    ).exists()

                    # Compute the next number while holding the unit lock.
                    self.incident_number = Incident.generate_incident_number(
                        self.unit,
                        reference_time=self.start_time,
                    )
                    super().save(*args, **kwargs)
                return
            except IntegrityError:
                # Clear the colliding candidate so the next loop regenerates
                # from the latest max serial after the other writer committed.
                self.incident_number = None
                if attempt >= max_attempts - 1:
                    raise


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT MEDIA
#
# Each Incident can have multiple attached photos or videos.
# Files are stored under MEDIA_ROOT/incident_media/<incident_id>/.
# ─────────────────────────────────────────────────────────────────────────────


def incident_media_path(instance: "IncidentMedia", filename: str) -> str:
    """
    Callable used by FileField's upload_to argument.
    Organises uploads as: incident_media/<incident_pk>/<filename>
    """
    return f"incident_media/{instance.incident_id}/{filename}"


class IncidentMedia(TimeStampedModel):
    """A photo or video file attached to an Incident."""

    IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp"})
    VIDEO_EXTENSIONS = frozenset({".mp4", ".webm", ".mov"})
    VIDEO_MIME_TYPES = {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mov": "video/quicktime",
    }

    incident = models.ForeignKey(
        "incidents.Incident",
        verbose_name=_("Incident"),
        on_delete=models.CASCADE,
        related_name="media_files",
    )

    file = models.FileField(
        _("File"),
        upload_to=incident_media_path,
        help_text=_("Photo (jpg/png) or video (mp4) file"),
    )

    caption = models.CharField(_("Caption"), max_length=255, blank=True, default="")
    tags = models.CharField(_("Tags"), max_length=200, blank=True, default="")

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Uploaded By"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = _("Incident Media")
        verbose_name_plural = _("Incident Media Files")
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.incident.title} — {self.file.name}"

    @property
    def file_extension(self) -> str:
        return PurePosixPath(self.file.name).suffix.lower()

    @property
    def is_image(self) -> bool:
        return self.file_extension in self.IMAGE_EXTENSIONS

    @property
    def is_video(self) -> bool:
        return self.file_extension in self.VIDEO_EXTENSIONS

    @property
    def video_mime_type(self) -> str:
        return self.VIDEO_MIME_TYPES.get(self.file_extension, "video/mp4")


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT LOG
#
# A chronological diary of actions taken during an incident response.
# The Unit In-Charge adds entries as events unfold.
# ─────────────────────────────────────────────────────────────────────────────


class IncidentLog(TimeStampedModel):
    """Time-stamped diary entry for an ongoing Incident."""

    incident = models.ForeignKey(
        "incidents.Incident",
        verbose_name=_("Incident"),
        on_delete=models.CASCADE,
        related_name="log_entries",
    )

    # Exact time the logged action occurred (may differ from created_at).
    timestamp = models.DateTimeField(_("Timestamp"))

    action_taken = models.TextField(
        _("Action Taken"),
        help_text=_("What was done at this point in the response"),
    )

    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Entered By"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = _("Incident Log Entry")
        verbose_name_plural = _("Incident Log Entries")
        ordering = ["timestamp"]

    def __str__(self) -> str:
        return f"{self.incident.title} @ {self.timestamp}: {self.action_taken[:60]}"


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT ASSIGNMENT
#
# Links a Volunteer to an Incident (M2M through-table with metadata).
# Equipment and Vehicle assignments are recorded as FK references to their
# respective models in the equipment / fleet apps.
# ─────────────────────────────────────────────────────────────────────────────


class IncidentAssignment(TimeStampedModel):
    """
    Assignment of a Volunteer to an Incident response team.

    One row per volunteer per incident. Actual days on site are recorded as
    child ``IncidentAssignmentPeriod`` rows (a flood may have several stints
    as people are recalled and redeployed). Role and deployment basis stay on
    this parent row for the whole incident.
    """

    incident = models.ForeignKey(
        "incidents.Incident",
        verbose_name=_("Incident"),
        on_delete=models.CASCADE,
        related_name="assignments",
    )

    volunteer = models.ForeignKey(
        "personnel.Volunteer",
        verbose_name=_("Volunteer"),
        on_delete=models.PROTECT,
        related_name="incident_assignments",
    )

    role = models.CharField(
        _("Role in Incident"),
        max_length=32,
        choices=IncidentAssignmentRole,
        default=IncidentAssignmentRole.FIREFIGHTER,
        help_text=_("Role this volunteer fills on this incident."),
    )

    deployment_basis = models.CharField(
        _("Deployment Basis"),
        max_length=32,
        choices=DeploymentBasis,
        default=DeploymentBasis.QRT,
        help_text=_(
            "QRT = operational experience only. "
            "Extraordinary = period days count toward days served."
        ),
    )

    assigned_at = models.DateTimeField(_("Assigned At"), auto_now_add=True)

    # Optional: notes on the volunteer's specific contribution.
    notes = models.TextField(_("Notes"), blank=True, default="")

    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Assigned By"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = _("Incident Assignment")
        verbose_name_plural = _("Incident Assignments")
        ordering = ["-assigned_at"]

        constraints = [
            models.UniqueConstraint(
                fields=["incident", "volunteer"],
                name="unique_volunteer_per_incident",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.volunteer.name} → {self.incident.title}"

    @property
    def counts_toward_days_served(self) -> bool:
        """Extraordinary deployments credit period days toward wage totals."""
        return self.deployment_basis == DeploymentBasis.EXTRAORDINARY

    def duty_days(self) -> int:
        """
        Inclusive calendar days across all periods on this assignment.

        Open-ended periods (blank end_date) use each period's effective end
        (incident close, or today while the incident is still open).
        """
        return sum(period.inclusive_duty_days() for period in self.periods.all())


class IncidentAssignmentPeriod(TimeStampedModel):
    """
    One continuous stint of a volunteer on an incident.

    ``end_date`` blank means the stint runs until the incident closes (or is
    still ongoing if the incident is open) — same behaviour short incidents
    had when duty was inferred from the whole incident span.
    """

    assignment = models.ForeignKey(
        IncidentAssignment,
        verbose_name=_("Assignment"),
        on_delete=models.CASCADE,
        related_name="periods",
    )

    start_date = models.DateField(_("Duty Start Date"))

    end_date = models.DateField(
        _("Duty End Date"),
        null=True,
        blank=True,
        help_text=_(
            "Leave blank if the volunteer stayed until the incident closed "
            "(or is still on site while the incident is open)."
        ),
    )

    class Meta:
        verbose_name = _("Incident Assignment Period")
        verbose_name_plural = _("Incident Assignment Periods")
        ordering = ["start_date", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__isnull=True)
                | models.Q(end_date__gte=models.F("start_date")),
                name="incident_period_end_on_or_after_start",
            ),
        ]

    def __str__(self) -> str:
        end_label = self.end_date.isoformat() if self.end_date else "open"
        return (
            f"{self.assignment.volunteer.name}: "
            f"{self.start_date.isoformat()} → {end_label}"
        )

    def clean(self):
        """Form/admin validation mirroring the DB check constraint."""
        super().clean()
        if self.end_date is not None and self.start_date and self.end_date < self.start_date:
            raise ValidationError(
                {"end_date": _("End date cannot be before start date.")},
            )

    def effective_end_date(self):
        """
        Last calendar day of this stint for display and day counts.

        Explicit ``end_date`` wins. Otherwise fall back to the incident's
        close time (``end_time``, or ``updated_at`` when already CLOSED).
        Returns ``None`` while the incident is still open and no end was set.
        """
        if self.end_date is not None:
            return self.end_date

        incident = self.assignment.incident
        if incident.end_time is not None:
            end_dt = incident.end_time
            if timezone.is_naive(end_dt):
                end_dt = timezone.make_aware(end_dt, timezone.get_current_timezone())
            return timezone.localtime(end_dt).date()

        if incident.status == IncidentStatus.CLOSED:
            end_dt = incident.updated_at
            if timezone.is_naive(end_dt):
                end_dt = timezone.make_aware(end_dt, timezone.get_current_timezone())
            return timezone.localtime(end_dt).date()

        return None

    def inclusive_duty_days(self) -> int:
        """Inclusive day count; open stints count through today."""
        end = self.effective_end_date()
        if end is None:
            end = timezone.localdate()
        if end < self.start_date:
            return 0
        return (end - self.start_date).days + 1


# ─────────────────────────────────────────────────────────────────────────────
# INCIDENT SOI ASSIGNMENT
#
# Parallel to IncidentAssignment but for Staff-officer Cum Instructors.
# Multiple SOIs may attend a major incident. There is no skill-role dropdown —
# their presence is command-level attendance leading volunteer teams.
# ─────────────────────────────────────────────────────────────────────────────


class IncidentSoiAssignment(TimeStampedModel):
    """
    Assignment of an SOI to an Incident response (command / leadership).

    A single incident may involve several SOIs; an SOI may be deployed to
    multiple incidents over time. Uniqueness on (incident, soi) prevents
    duplicate rows for the same person on one call.
    """

    incident = models.ForeignKey(
        "incidents.Incident",
        verbose_name=_("Incident"),
        on_delete=models.CASCADE,
        related_name="soi_assignments",
    )

    soi = models.ForeignKey(
        "personnel.Soi",
        verbose_name=_("SOI"),
        on_delete=models.PROTECT,
        related_name="incident_assignments",
    )

    assigned_at = models.DateTimeField(_("Assigned At"), auto_now_add=True)

    notes = models.TextField(_("Notes"), blank=True, default="")

    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Assigned By"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="incident_soi_assignments_made",
    )

    class Meta:
        verbose_name = _("Incident SOI Assignment")
        verbose_name_plural = _("Incident SOI Assignments")
        ordering = ["-assigned_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["incident", "soi"],
                name="unique_soi_per_incident",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.soi.name} → {self.incident.title}"


# ─────────────────────────────────────────────────────────────────────────────
# SHOWCASE — curated public highlight of a past incident
#
# Admins create Showcase rows in Django admin. The public site always opens on
# the latest published Showcase (Employee-of-the-Month style) and lets visitors
# step back through earlier published entries. Media is not copied: the public
# page reads every IncidentMedia file on the linked Incident.
# ─────────────────────────────────────────────────────────────────────────────


class Showcase(TimeStampedModel):
    """
    Curated public feature of one Incident for the website Showcase page.

    ``description`` is deliberately independent of ``Incident.description`` so
    editors can write a polished narrative for citizens. ``published_at`` drives
    chronological ordering for the "latest" page and older/newer navigation.
    """

    # PROTECT keeps historical Showcase rows if someone tries to delete the
    # source Incident — unlink or unpublish the Showcase first instead.
    incident = models.ForeignKey(
        "incidents.Incident",
        verbose_name=_("Incident"),
        on_delete=models.PROTECT,
        related_name="showcases",
        help_text=_(
            "Source incident. The public page shows all media attached to this "
            "incident automatically.",
        ),
    )

    # Display title for the public page. May match the Incident title or be
    # refined; admin save_model fills it from the Incident when left blank.
    title = models.CharField(
        _("Title"),
        max_length=255,
        blank=True,
        default="",
        help_text=_(
            "Public headline. Leave blank to use the Incident title on save.",
        ),
    )

    # Refined copy for visitors — not the same field as Incident.description.
    description = models.TextField(
        _("Showcase Description"),
        help_text=_("Polished narrative shown on the public Showcase page."),
    )

    # Unpublished rows stay in admin but are excluded from public URLs/neighbors.
    is_published = models.BooleanField(
        _("Published"),
        default=True,
        help_text=_("Uncheck to hide this Showcase from the public site."),
    )

    # Explicit publish timestamp so "latest" is editorial, not just created_at.
    # Defaults to "now" when the row is first saved while published.
    published_at = models.DateTimeField(
        _("Published At"),
        null=True,
        blank=True,
        help_text=_(
            "Controls chronological order on the public Showcase. "
            "Set automatically on first publish if left empty.",
        ),
    )

    class Meta:
        verbose_name = _("Showcase")
        verbose_name_plural = _("Showcases")
        # Newest featured first; pk breaks ties when timestamps match.
        ordering = ["-published_at", "-pk"]

    def __str__(self) -> str:
        # Prefer the curated title; fall back to the linked Incident title.
        label = (self.title or "").strip() or getattr(self.incident, "title", "")
        return label or f"Showcase #{self.pk}"

    def save(self, *args, **kwargs):
        """
        Fill blank title from the Incident and stamp published_at when needed.

        Django's Model.save() is the normal insert/update path used by admin
        and factories. We only auto-fill fields that are empty so editors can
        still override title and published_at deliberately.
        """
        # Copy Incident.title when the Showcase title box was left empty.
        if not (self.title or "").strip() and self.incident_id:
            self.title = self.incident.title
        # First time a published Showcase is saved without a date → use now().
        if self.is_published and self.published_at is None:
            self.published_at = timezone.now()
        super().save(*args, **kwargs)

    @classmethod
    def published_queryset(cls):
        """
        Return Showcases visible on the public site.

        ``published_at`` must be set so neighbor queries using that column
        stay well-defined. Unpublished or undated rows stay admin-only.
        """
        return cls.objects.filter(is_published=True, published_at__isnull=False)


class ShowcaseSpecialMention(TimeStampedModel):
    """
    One Volunteer or SOI called out on a Showcase for a commendable act.

    Exactly one of ``volunteer`` / ``soi`` must be set (enforced in clean()).
    ``rank`` is free text because Volunteer and SOI models have no rank field;
    editors type values such as "SOI", "Volunteer", or "Team Leader".
    """

    showcase = models.ForeignKey(
        Showcase,
        verbose_name=_("Showcase"),
        on_delete=models.CASCADE,
        related_name="special_mentions",
    )

    # Nullable FKs (not GenericForeignKey) so Django admin autocomplete works
    # cleanly on VolunteerAdmin / SoiAdmin search_fields.
    volunteer = models.ForeignKey(
        "personnel.Volunteer",
        verbose_name=_("Volunteer"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="showcase_mentions",
    )

    soi = models.ForeignKey(
        "personnel.Soi",
        verbose_name=_("SOI"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="showcase_mentions",
    )

    # Displayed under the person's name on the public page (required).
    rank = models.CharField(
        _("Rank"),
        max_length=128,
        help_text=_('e.g. "SOI", "Volunteer", "Team Leader".'),
    )

    # The commendable act / citation text shown beside the portrait.
    commendation = models.TextField(
        _("Commendable Act"),
        help_text=_("Short citation of what this person did."),
    )

    # Lower numbers appear first in the public mentions strip.
    sort_order = models.PositiveIntegerField(
        _("Sort Order"),
        default=0,
        help_text=_("Lower numbers appear first."),
    )

    class Meta:
        verbose_name = _("Showcase Special Mention")
        verbose_name_plural = _("Showcase Special Mentions")
        ordering = ["sort_order", "pk"]

    def __str__(self) -> str:
        return f"{self.person_name} — {self.rank}"

    def clean(self):
        """
        Require exactly one linked person (Volunteer XOR SOI).

        Model.clean() runs from full_clean() — Django admin and ModelForms call
        that before save. Direct queryset.update() / bulk_create skip this, so
        admin and forms remain the intended write path.
        """
        super().clean()
        has_volunteer = self.volunteer_id is not None
        has_soi = self.soi_id is not None
        if has_volunteer == has_soi:
            # Both set OR both empty — either case is invalid.
            raise ValidationError(
                {
                    "volunteer": _(
                        "Select exactly one of Volunteer or SOI for this mention.",
                    ),
                    "soi": _(
                        "Select exactly one of Volunteer or SOI for this mention.",
                    ),
                },
            )

    @property
    def person_name(self) -> str:
        """Return the display name of the linked Volunteer or SOI."""
        if self.volunteer_id and self.volunteer is not None:
            return self.volunteer.name
        if self.soi_id and self.soi is not None:
            return self.soi.name
        return ""

    @property
    def person_kind(self) -> str:
        """Return a short label for the linked person type."""
        if self.volunteer_id:
            return "Volunteer"
        if self.soi_id:
            return "SOI"
        return ""

    @property
    def avatar(self):
        """
        Return the ImageFieldFile for the linked person's portrait, or None.

        Templates check ``mention.avatar`` before using ``mention.avatar.url``
        so missing photos fall back to a CSS silhouette placeholder.
        """
        if self.volunteer_id and self.volunteer is not None and self.volunteer.avatar:
            return self.volunteer.avatar
        if self.soi_id and self.soi is not None and self.soi.avatar:
            return self.soi.avatar
        return None
