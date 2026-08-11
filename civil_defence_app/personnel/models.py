"""
Personnel app models.

This app is the heart of the Civil Defence database.  It stores two things:

1.  Unit  — a Civil Defence district/unit (e.g. ALIPURDUAR, BANKURA …).
            Equipment, Fleet and Incidents all reference this same model, so it
            lives here as the canonical source.  Other apps import it with a
            string reference ("personnel.Unit") to avoid circular imports.

2.  Volunteer — a single Civil Defence volunteer record.  All 25 columns from
                the source Excel / Parquet file are mapped here, with proper
                field types (CharField, DateField, BooleanField …) rather than
                storing everything as raw text.

Django models are Python classes that inherit from django.db.models.Model.
Each class attribute that is a Field instance becomes a database column.
The __str__ method controls what Django shows when it needs to represent an
object as a string (e.g. in the admin, dropdowns, shell).
"""

import calendar
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils.encoding import iri_to_uri
from django.utils.translation import gettext_lazy as _

# ─────────────────────────────────────────────────────────────────────────────
# AADHAAR VALIDATION (MODEL LAYER)
#
# UIDAI Aadhaar numbers are exactly 12 digits.  We store them as text (not int)
# so leading zeros are preserved, but we never keep spaces or other separators.
# RegexValidator runs only when the field is non-empty if blank=True — Django
# skips validators for empty values in CharField.clean(), so blank="" stays OK.
# ─────────────────────────────────────────────────────────────────────────────

# Pattern: start of string, exactly twelve digit characters, end of string.
# No spaces, dashes, or extra digits are allowed after compression.
AADHAAR_REGEX = r"^\d{12}$"

# Shared validator instance so forms, admin, and Model.full_clean() all reject
# the same invalid shapes with one clear error message.
AADHAAR_VALIDATOR = RegexValidator(
    regex=AADHAAR_REGEX,
    message=_("Enter exactly 12 digits (no spaces or dashes)."),
)


def normalize_aadhaar(raw) -> str:
    """
    Strip non-digits from an Aadhaar-like value.

    Returns the 12-digit string when (and only when) the digits compress to
    exactly 12.  Anything else — including empty / missing — returns "".
    Callers use this before save/import so spaced values like
    "4522 1011 5273" become "452210115273", while garbage is discarded.
    """
    # None / missing cells from Excel or CSV should become empty, not "None".
    if raw is None:
        return ""
    # re.sub removes every non-digit (\\D).  str(raw) covers int cells from Excel.
    digits = re.sub(r"\D", "", str(raw))
    # Only accept a true Aadhaar length; do not truncate longer digit strings.
    if len(digits) == 12:
        return digits
    return ""

# ─────────────────────────────────────────────────────────────────────────────
# CHOICES
#
# Django's TextChoices / IntegerChoices create enum-like objects.
# Each member has a .value (stored in DB) and a .label (shown to humans).
# Using choices enforces consistency and lets forms auto-generate dropdowns.
# ─────────────────────────────────────────────────────────────────────────────


class GenderChoice(models.TextChoices):
    """Biological sex / gender of the volunteer as recorded in the source data."""

    MALE = "M", _("Male")
    FEMALE = "F", _("Female")
    OTHER = "O", _("Other / Not Specified")


class CategoryChoice(models.TextChoices):
    """Social category as per Indian government classification."""

    GENERAL = "GEN", _("General")
    SC = "SC", _("Scheduled Caste")
    ST = "ST", _("Scheduled Tribe")
    OBC_A = "OBC-A", _("OBC-A")
    OBC_B = "OBC-B", _("OBC-B")
    OTHER = "OTHER", _("Other")


class BloodGroupChoice(models.TextChoices):
    """ABO + Rh blood group system."""

    A_POS = "A+", _("A+")
    A_NEG = "A-", _("A-")
    B_POS = "B+", _("B+")
    B_NEG = "B-", _("B-")
    AB_POS = "AB+", _("AB+")
    AB_NEG = "AB-", _("AB-")
    O_POS = "O+", _("O+")
    O_NEG = "O-", _("O-")
    UNKNOWN = "UNK", _("Unknown")


# ─────────────────────────────────────────────────────────────────────────────
# ABSTRACT TIMESTAMP MIXIN
#
# An abstract model is a base class that itself is NOT turned into a database
# table.  Any model that inherits from it gets those fields automatically.
# We use this to add created_at / updated_at to every model without repeating
# the field definitions everywhere.
# ─────────────────────────────────────────────────────────────────────────────


class TimeStampedModel(models.Model):
    """Mixin that adds created_at and updated_at to any model."""

    # auto_now_add=True → Django sets this field to now() when the row is
    # first inserted and never changes it again.
    created_at = models.DateTimeField(auto_now_add=True)

    # auto_now=True → Django sets this field to now() every time .save() is
    # called, so it always reflects the last modification time.
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # abstract=True tells Django NOT to create a DB table for this model.
        # It is only used as a base class.
        abstract = True


# ─────────────────────────────────────────────────────────────────────────────
# UNIT MODEL
#
# Represents a Civil Defence district unit, e.g. "ALIPURDUAR".
# This is the organisational container for Volunteers, Equipment, Fleet and
# Incidents.  Other apps reference it via a ForeignKey to "personnel.Unit".
# ─────────────────────────────────────────────────────────────────────────────


class Unit(TimeStampedModel):
    """
    A Civil Defence district / operational unit.

    The 23 districts loaded from the parquet file each become one Unit row.
    Future units can be added through the admin or management commands.

    Units may form a parent–child tree. A parent Unit In-Charge (for example
    ``Kolkata, HQ``) owns incidents for their own unit but may dispatch
    resources and download office-duty CSVs that include every descendant
    unit. Leaf units (for example ``KOLKATA (CSA)``) stay single-unit scoped.
    """

    # The official name of the unit as it appears in the source Excel sheet
    # (e.g. "ALIPURDUAR", "KOLKATA (NSA)").
    name = models.CharField(
        _("Unit Name"),
        max_length=120,
        unique=True,  # No two units can have the same name.
        help_text=_("Official district / unit name (e.g. ALIPURDUAR)"),
    )

    # A human-readable short code used in URLs and reports.
    # SlugField stores URL-safe strings: lowercase letters, numbers, hyphens.
    slug = models.SlugField(
        _("Slug"),
        max_length=60,
        unique=True,
        help_text=_("Auto-generated URL-safe identifier (e.g. alipurduar)"),
    )

    # Optional free-text description or notes about the unit.
    description = models.TextField(_("Description"), blank=True, default="")

    # Self-referential FK: a parent unit (e.g. HQ) can manage several child
    # units. ``related_name="children"`` lets you write ``hq.children.all()``.
    # PROTECT blocks deleting a parent while children still point at it.
    # null/blank keep ordinary district units as independent roots.
    parent = models.ForeignKey(
        "self",
        verbose_name=_("Parent unit"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="children",
        help_text=_(
            "Optional parent. A Unit In-Charge of the parent may use "
            "resources from this unit and its descendants.",
        ),
    )

    class Meta:
        verbose_name = _("Unit")
        verbose_name_plural = _("Units")
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    def managed_unit_ids(self) -> list[int]:
        """
        Return this unit's primary key plus every descendant's pk.

        Walks the tree breadth-first so deep nesting (grandchildren, …) works
        without recursion limits. Leaf units return ``[self.pk]`` only.

        Results are cached (Redis in production, LocMem locally) and invalidated
        whenever any Unit is saved or deleted — see ``selection_cache``.
        """
        from civil_defence_app.personnel.selection_cache import (
            get_or_set_managed_unit_ids,
        )

        # Cache the expensive tree walk; compute_fn runs only on miss.
        return get_or_set_managed_unit_ids(self.pk, self._compute_managed_unit_ids)

    def _compute_managed_unit_ids(self) -> list[int]:
        """Uncached BFS walk used by :meth:`managed_unit_ids` on cache miss."""
        # Start with ourselves — the owning / "home" unit is always in scope.
        ids: list[int] = [self.pk]
        seen = {self.pk}
        # ``frontier`` is the set of parents whose children we have not
        # expanded yet. Each loop replaces it with the next generation.
        frontier = [self.pk]
        while frontier:
            children = list(
                Unit.objects.filter(parent_id__in=frontier)
                .exclude(pk__in=seen)
                .values_list("pk", flat=True),
            )
            if not children:
                break
            ids.extend(children)
            seen.update(children)
            frontier = children
        return ids

    def managed_units(self):
        """
        QuerySet of this unit and all descendants, ordered by name.

        Use this for form querysets (volunteers, equipment, vehicles) and for
        combined office-duty CSV generation.
        """
        return Unit.objects.filter(pk__in=self.managed_unit_ids()).order_by("name")

    def clean(self):
        """
        Reject parent links that would create a cycle in the unit tree.

        Django calls ``clean()`` from ModelForms and ``full_clean()``. Admin
        saves go through this path, so a mistaken HQ → CSA → HQ loop is
        blocked before it reaches the database.
        """
        super().clean()
        if self.parent_id is None:
            return
        # A unit cannot be its own parent.
        if self.pk is not None and self.parent_id == self.pk:
            raise ValidationError({"parent": _("A unit cannot be its own parent.")})
        # Walk upward from the chosen parent. If we ever meet ``self``, the
        # new link would close a cycle (e.g. making an ancestor a child).
        ancestor = self.parent
        guard = 0
        while ancestor is not None:
            if self.pk is not None and ancestor.pk == self.pk:
                raise ValidationError(
                    {
                        "parent": _(
                            "Cannot set parent: that unit is already a "
                            "descendant of this unit.",
                        ),
                    },
                )
            ancestor = ancestor.parent
            # Hard stop against corrupt existing data with a pre-existing cycle.
            guard += 1
            if guard > 100:
                raise ValidationError(
                    {"parent": _("Unit parent chain is too deep or cyclic.")},
                )


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER MODEL
#
# Maps 1:1 to a row in civil_defence_raw.parquet.
# Every field is documented with its source column name for traceability.
# Messy free-text fields from the raw data (bank_details, guardian_address,
# basic_training, special_training) are stored as TextField to avoid
# truncation; they can be parsed / structured later.
# ─────────────────────────────────────────────────────────────────────────────


class Volunteer(TimeStampedModel):
    """
    A Civil Defence volunteer record sourced from FinalReportDatabase.xlsx.

    Each volunteer belongs to exactly one Unit (district).  The `block` field
    further subdivides the unit into a sub-area (e.g. town / Block Development
    Office area).

    Training and incident relationships are defined via M2M / FK from the
    training and incidents apps respectively, keeping this model lean.
    """

    # ── Organisational ───────────────────────────────────────────────────────

    # ForeignKey means "many Volunteers can belong to one Unit".
    # on_delete=PROTECT prevents accidentally deleting a Unit that still has
    # volunteers attached.
    unit = models.ForeignKey(
        "personnel.Unit",
        verbose_name=_("Unit"),
        on_delete=models.PROTECT,
        related_name="volunteers",
    )

    # Serial number within the unit (from the Excel 'Sl No.' column).
    # Not the primary key — Django auto-creates a BigAutoField PK.
    serial_no = models.CharField(
        _("Serial No."),
        max_length=20,
        help_text=_("Serial number within the unit register"),
    )

    # The Block Development Office area or municipality ward within the unit.
    # Some source rows stuffed the full address into this column (up to 217 chars),
    # so we use 500 to accommodate the worst case.
    block = models.CharField(
        _("Block / Area"),
        max_length=500,
        blank=True,
        default="",
    )

    # ── Personal Information ──────────────────────────────────────────────────

    name = models.CharField(_("Full Name"), max_length=255)

    # Gender stored as a single-character code; displayed via GenderChoice labels.
    gender = models.CharField(
        _("Gender"),
        max_length=1,
        choices=GenderChoice,
        default=GenderChoice.OTHER,
    )

    category = models.CharField(
        _("Social Category"),
        max_length=6,
        choices=CategoryChoice,
        default=CategoryChoice.GENERAL,
    )

    blood_group = models.CharField(
        _("Blood Group"),
        max_length=4,
        choices=BloodGroupChoice,
        default=BloodGroupChoice.UNKNOWN,
    )

    # Date of birth; null=True because some source rows had unparsable dates.
    dob = models.DateField(_("Date of Birth"), null=True, blank=True)

    # The date this volunteer reaches 60 years (retirement threshold).
    date_60 = models.DateField(
        _("Date of Attaining 60 Years"),
        null=True,
        blank=True,
    )

    # ── Contact Information ───────────────────────────────────────────────────

    # Some rows contain multiple numbers separated by commas/spaces (up to 50 chars).
    mobile = models.CharField(
        _("Mobile / Phone No."),
        max_length=60,
        blank=True,
        default="",
    )
    email = models.EmailField(_("Email"), max_length=254, blank=True, default="")

    # Free-text blob: "Father's Name … Permanent Address".
    # Kept as-is from source; structured address fields can be added later.
    guardian_address = models.TextField(
        _("Guardian Name, Contact & Permanent Address"),
        blank=True,
        default="",
    )

    # ── Government IDs & Schemes ──────────────────────────────────────────────

    # Aadhaar is a 12-digit national ID.  Stored as a string so leading zeros
    # survive.  Values must be exactly 12 digits (or blank); spaces/garbage are
    # stripped or cleared by migration / normalize_aadhaar() before save.
    aadhar_no = models.CharField(
        _("Aadhaar Card No."),
        max_length=12,
        blank=True,
        default="",
        validators=[AADHAAR_VALIDATOR],
    )

    # HRMS is a government HR management system ID (e.g. "W2017021570").
    hrms_id = models.CharField(_("HRMS ID"), max_length=30, blank=True, default="")

    # Swasthya Sathi is a West Bengal state health insurance scheme.
    # The source data has Y/N; we store it as a boolean.
    swasthya_sathi = models.BooleanField(
        _("Enrolled in Swasthya Sathi Scheme"),
        default=False,
    )

    # ── Education & Skills ────────────────────────────────────────────────────

    qualification = models.CharField(
        _("Academic Qualification"),
        max_length=100,
        blank=True,
        default="",
    )

    computer_knowledge = models.BooleanField(
        _("Has Computer Knowledge"),
        default=False,
    )

    # ── Bank Details ──────────────────────────────────────────────────────────

    # Free-text blob from source: "Bank Name, Branch, IFSC, A/C no."
    # Kept unstructured intentionally; proper bank fields can be normalised later.
    bank_details = models.TextField(_("Bank Account Details"), blank=True, default="")

    # ── Civil Defence Registration & Training ─────────────────────────────────

    registration_date = models.DateField(
        _("Date of Registration as CD Volunteer"),
        null=True,
        blank=True,
    )

    # Free-text details of the Basic CD Training course as recorded in source.
    # e.g. "PLACE-ALIPURDUAR CIRCUIT HOUSE, (09.12.2013 TO 13.12.2013)"
    # Structured rows: `seed_training_from_volunteers` parses this text, creates
    # TrainingInstance + TrainingAttendance linking to "Civil Defence Basic Training".
    # This field is kept as the immutable audit trail from the import.
    basic_training_details = models.TextField(
        _("Basic Training Details (Raw)"),
        blank=True,
        default="",
    )

    # e.g. "1.AAPDA MITRA 2.MDT 3. FIRE FIGHTING …"
    # Parsed tokens map to canonical Training programmes (Aapda Mitra, MDT, …);
    # see `training.parsers` and the same seed command.
    special_training_details = models.TextField(
        _("Special Training Details (Raw)"),
        blank=True,
        default="",
    )

    extra_activities = models.TextField(
        _("Extra Curricular Activities"),
        blank=True,
        default="",
    )

    # Running log for commendations and noteworthy service contributions.
    exceptional_performance = models.TextField(
        _("Exceptional Performance"),
        blank=True,
        default="",
        help_text=_(
            "Running log of notable achievements, commendations, and good work citations.",
        ),
    )

    # Reference string for the linked document PDF (e.g. "01_PALASH DHAR_AP.pdf").
    # Actual file upload is handled separately through media storage.
    documents_ref = models.CharField(
        _("Documents Reference"),
        max_length=500,
        blank=True,
        default="",
    )

    # Optional portrait photo shown on volunteer detail / dispatch chips.
    # ImageField stores the file under MEDIA_ROOT via upload_to; blank/null
    # keep existing roster rows valid until an operator uploads a photo.
    avatar = models.ImageField(
        _("Avatar"),
        upload_to="personnel/volunteers/avatars/",
        blank=True,
        null=True,
        help_text=_("Optional profile photograph of the volunteer."),
    )

    # ── Status ────────────────────────────────────────────────────────────────

    is_active = models.BooleanField(
        _("Is Active"),
        default=True,
        help_text=_("Uncheck to deactivate without deleting the record"),
    )

    # When a volunteer is removed from active service (de-rostered), the web UI
    # records the effective date and a free-text reason. These fields support
    # audit and reporting; `is_active=False` is what excludes them from dispatch,
    # training pickers, and the public volunteer list.
    derostered_on = models.DateField(
        _("De-rostered on"),
        null=True,
        blank=True,
        help_text=_("Date removed from active roster (if de-rostered)."),
    )
    deroster_reason = models.TextField(
        _("De-roster reason"),
        blank=True,
        default="",
        help_text=_("Why this volunteer was de-rostered from service."),
    )

    class Meta:
        verbose_name = _("Volunteer")
        verbose_name_plural = _("Volunteers")
        # Default list order by name then unit (case-sensitive at the Meta
        # level — Django Meta.ordering cannot use Lower()). List views and
        # selection helpers use volunteer_scope.volunteer_name_order() for
        # case-insensitive A–Z sorting in the UI.
        ordering = ["name", "unit__name"]

        # Composite uniqueness: a serial number is unique within a unit.
        # DB-level Aadhaar check mirrors AADHAAR_VALIDATOR so bulk updates
        # cannot bypass the 12-digit rule (validators alone only run on forms /
        # full_clean).
        constraints = [
            models.UniqueConstraint(
                fields=["unit", "serial_no"],
                name="unique_volunteer_serial_per_unit",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(aadhar_no="")
                    | models.Q(aadhar_no__regex=AADHAAR_REGEX)
                ),
                name="volunteer_aadhar_no_12_digits_or_empty",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.unit.name})"

    def get_age(self) -> int | None:
        """Calculate current age from date of birth."""
        if not self.dob:
            return None
        from django.utils import timezone

        today = timezone.now().date()
        age = today.year - self.dob.year
        # Subtract 1 if birthday has not yet occurred this year
        if (today.month, today.day) < (self.dob.month, self.dob.day):
            age -= 1
        return age

    @property
    def documents_file_url(self) -> str:
        """
        URL to the volunteer PDF (or other file) named in ``documents_ref``.

        ``documents_ref`` is stored as a path relative to uploaded media: either
        a bare filename (served from ``MEDIA_ROOT`` / the bucket ``media/`` prefix)
        or a subpath such as ``volunteers/01_name.pdf``.  ``iri_to_uri`` turns
        that into a valid URI (e.g. spaces become ``%20``) for use in ``<a href>``.
        """
        ref = (self.documents_ref or "").strip()
        if not ref:
            return ""
        base = settings.MEDIA_URL
        if not base.endswith("/"):
            base = f"{base}/"
        ref_norm = ref.replace("\\", "/").lstrip("/")
        return iri_to_uri(f"{base}{ref_norm}")


# ─────────────────────────────────────────────────────────────────────────────
# SOI — Staff-officer Cum Instructor (permanent rank)
#
# SOIs are permanent Civil Defence employees (salary, not day-wages). They are
# the first commanding level above Volunteers: they lead volunteer teams on
# incidents, participate in trainings, and conduct Awareness Programmes.
#
# Unlike Volunteer roster rows, an SOI may optionally be linked to a User
# account (Admin or Unit In-Charge) so the same person can log into the app.
# There is no office-duty / days-worked wage ledger for SOIs.
# ─────────────────────────────────────────────────────────────────────────────


def soi_avatar_upload_to(instance: "Soi", filename: str) -> str:
    """
    Build the MEDIA path for an SOI avatar upload.

    Django calls this whenever an ImageField is saved.  We keep every SOI
    portrait under one folder so media backups and CDN rules stay simple.
    ``Path(filename).name`` strips any client-supplied directory traversal
    from the original filename.
    """
    # Import Path locally so this helper stays usable even if the module
    # top-level imports change later (keeps the callable self-contained).
    from pathlib import Path

    safe_name = Path(filename).name
    return f"personnel/sois/avatars/{safe_name}"


class Soi(TimeStampedModel):
    """
    Staff-officer Cum Instructor — permanent employee posted to one Unit.

    SOIs command Volunteers in the field, take part in trainings, and (in a
    later UI) run Awareness Programmes for citizens.  They are paid a salary
    rather than wages based on days worked, so they are *not* included in the
    Volunteer office-duty CSV wage workflow.
    """

    # ── Organisational ───────────────────────────────────────────────────────

    # Every SOI is posted to exactly one Unit (district / HQ child). PROTECT
    # stops accidental Unit deletion while SOIs still reference it.
    unit = models.ForeignKey(
        "personnel.Unit",
        verbose_name=_("Unit"),
        on_delete=models.PROTECT,
        related_name="sois",
    )

    # ── Personal Information ──────────────────────────────────────────────────

    name = models.CharField(_("Full Name"), max_length=255)

    # Same single-letter gender codes as Volunteer (M / F / O).
    gender = models.CharField(
        _("Gender"),
        max_length=1,
        choices=GenderChoice,
        default=GenderChoice.OTHER,
    )

    # Date of birth; optional until HR records are complete.
    dob = models.DateField(_("Date of Birth"), null=True, blank=True)

    blood_group = models.CharField(
        _("Blood Group"),
        max_length=4,
        choices=BloodGroupChoice,
        default=BloodGroupChoice.UNKNOWN,
    )

    # Residential / correspondence address (free text).
    address = models.TextField(_("Address"), blank=True, default="")

    # ── Government IDs ────────────────────────────────────────────────────────

    # Aadhaar: exactly 12 digits or blank — same rules as Volunteer.
    aadhar_no = models.CharField(
        _("Aadhaar Card No."),
        max_length=12,
        blank=True,
        default="",
        validators=[AADHAAR_VALIDATOR],
    )

    # Government HRMS employee number for permanent staff.
    hrms_number = models.CharField(
        _("HRMS Number"),
        max_length=30,
        blank=True,
        default="",
        help_text=_("Permanent employee ID in the government HRMS system."),
    )

    # Optional portrait; blank until an operator uploads one.
    avatar = models.ImageField(
        _("Avatar"),
        upload_to=soi_avatar_upload_to,
        blank=True,
        null=True,
        help_text=_("Optional profile photograph of the SOI."),
    )

    # Optional login account. SET_NULL keeps the SOI roster row if the User
    # is deleted. related_name="soi_profile" lets code do user.soi_profile.
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Linked User Account"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="soi_profile",
        help_text=_(
            "Optional app login for this SOI. When set, the user must hold "
            "Admin or Unit In-Charge role.",
        ),
    )

    # Soft deactivate without deleting historical incident/training links.
    is_active = models.BooleanField(
        _("Is Active"),
        default=True,
        help_text=_("Uncheck to deactivate without deleting the record"),
    )

    class Meta:
        verbose_name = _("SOI")
        verbose_name_plural = _("SOIs")
        ordering = ["unit", "name"]
        constraints = [
            # Same Aadhaar integrity rule as Volunteer: empty string OR 12 digits.
            models.CheckConstraint(
                condition=(
                    models.Q(aadhar_no="")
                    | models.Q(aadhar_no__regex=AADHAAR_REGEX)
                ),
                name="soi_aadhar_no_12_digits_or_empty",
            ),
        ]

    def __str__(self) -> str:
        # Show unit so Admin statewide lists can tell same-named SOIs apart.
        return f"{self.name} ({self.unit.name})"

    def clean(self):
        """
        Validate optional User link against allowed application roles.

        Django calls clean() from full_clean() (forms, admin). We only allow
        linking an SOI to a User whose role is ADMIN or UNIT_IN_CHARGE —
        Volunteer-role accounts must not become SOI logins.
        """
        # Call Model.clean() first so any parent/mixin checks still run.
        super().clean()
        # No linked user → nothing to validate (roster-only SOI is allowed).
        if self.user_id is None:
            return
        # Import lazily to avoid circular imports at module load time
        # (users.models already FKs personnel.Unit).
        from civil_defence_app.users.models import UserRole

        role = getattr(self.user, "role", None)
        if role not in {UserRole.ADMIN, UserRole.UNIT_IN_CHARGE}:
            raise ValidationError(
                {
                    "user": _(
                        "Linked user must have Admin or Unit In-Charge role.",
                    ),
                },
            )

    def get_age(self) -> int | None:
        """Calculate current age from date of birth (same logic as Volunteer)."""
        if not self.dob:
            return None
        from django.utils import timezone

        today = timezone.now().date()
        age = today.year - self.dob.year
        if (today.month, today.day) < (self.dob.month, self.dob.day):
            age -= 1
        return age


# ─────────────────────────────────────────────────────────────────────────────
# MONTHLY DUTY — OFFICE OR QRT (CSV workflow)
#
# UICs upload one CSV per unit per calendar month with days worked per
# volunteer and a Nature of Duty code (O = Office, Q = QRT). Uniqueness on
# (volunteer, year, month) means a volunteer is either Office or QRT that
# month — never both — and re-uploads upsert the same row.
# ─────────────────────────────────────────────────────────────────────────────


class DutyNature(models.TextChoices):
    """
    Nature of monthly duty uploaded via CSV.

    Stored as single-letter codes matching the CSV ``nature_of_duty`` column
    so operators can fill the template without looking up long labels.
    """

    OFFICE = "O", _("Office")
    QRT = "Q", _("QRT")


class VolunteerOfficeDutyMonth(TimeStampedModel):
    """
    Total days a volunteer worked Office or QRT duty in a calendar month.

    Uniqueness on (volunteer, year, month) so re-uploading a unit CSV upserts.
    ``nature_of_duty`` distinguishes Office (O) from Quick Response Team (Q).
    """

    volunteer = models.ForeignKey(
        "personnel.Volunteer",
        verbose_name=_("Volunteer"),
        on_delete=models.CASCADE,
        related_name="office_duty_months",
    )
    year = models.PositiveSmallIntegerField(_("Year"))
    month = models.PositiveSmallIntegerField(_("Month"))
    days_worked = models.PositiveSmallIntegerField(_("Days worked"))
    # O = clerical Office duty; Q = Quick Response Team preparedness duty.
    # Default O keeps existing rows and older CSVs without the column valid.
    nature_of_duty = models.CharField(
        _("Nature of Duty"),
        max_length=1,
        choices=DutyNature,
        default=DutyNature.OFFICE,
        help_text=_("O = Office duty, Q = QRT duty."),
    )
    # Stores the UIC or HQ Admin who uploaded the CSV that assigned this
    # monthly duty. Displayed as "Assigned by" on the volunteer service
    # log, matching IncidentAssignment.assigned_by for wage accountability.
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Assigned By"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_office_duty_months",
        help_text=_(
            "Unit In-Charge or Admin who assigned this monthly duty via CSV upload.",
        ),
    )

    class Meta:
        verbose_name = _("Volunteer monthly duty")
        verbose_name_plural = _("Volunteer monthly duties")
        ordering = ["-year", "-month", "volunteer__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["volunteer", "year", "month"],
                name="unique_volunteer_office_duty_month",
            ),
            models.CheckConstraint(
                condition=models.Q(month__gte=1) & models.Q(month__lte=12),
                name="office_duty_month_month_range",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.month is not None and (self.month < 1 or self.month > 12):
            raise ValidationError({"month": _("Month must be between 1 and 12.")})
        if (
            self.year is not None
            and self.month is not None
            and self.days_worked is not None
        ):
            _w, max_days = calendar.monthrange(int(self.year), int(self.month))
            if self.days_worked > max_days:
                raise ValidationError(
                    {
                        "days_worked": _(
                            "Cannot exceed %(max)d days in this month.",
                        )
                        % {"max": max_days},
                    },
                )

    def __str__(self) -> str:
        nature = self.get_nature_of_duty_display()
        return (
            f"{self.volunteer.name} {self.year}-{self.month:02d}: "
            f"{self.days_worked}d ({nature})"
        )


class OfficeDutyMonthSubmission(TimeStampedModel):
    """
    Tracks that a unit has submitted office-duty CSV data for a calendar month.

    Updated on each successful upload so admins can see which units filed.
    """

    unit = models.ForeignKey(
        "personnel.Unit",
        verbose_name=_("Unit"),
        on_delete=models.CASCADE,
        related_name="office_duty_month_submissions",
    )
    year = models.PositiveSmallIntegerField(_("Year"))
    month = models.PositiveSmallIntegerField(_("Month"))
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Submitted By"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="office_duty_month_submissions",
    )

    class Meta:
        verbose_name = _("Office duty month submission")
        verbose_name_plural = _("Office duty month submissions")
        ordering = ["-year", "-month", "unit__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["unit", "year", "month"],
                name="unique_unit_office_duty_month_submission",
            ),
            models.CheckConstraint(
                condition=models.Q(month__gte=1) & models.Q(month__lte=12),
                name="office_duty_submission_month_range",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.unit.name} {self.year}-{self.month:02d}"
