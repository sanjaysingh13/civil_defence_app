"""
Units app models.

A Unit is a Civil Defence district / operational organisation (e.g.
ALIPURDUAR, Kolkata HQ). Volunteers, SOIs, incidents, trainings, bandobusts,
equipment, and vehicles all point at this model via ForeignKey.

Other apps import it with a string reference ("units.Unit") to avoid circular
imports between apps.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _


class TimeStampedModel(models.Model):
    """
    Abstract mixin that adds created_at / updated_at to any concrete model.

    abstract=True means Django does NOT create a DB table for this class —
    subclasses just inherit the two timestamp columns.
    """

    # Set once when the row is first inserted; never updated afterwards.
    created_at = models.DateTimeField(auto_now_add=True)
    # Refreshed to "now" on every .save() call.
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Unit(TimeStampedModel):
    """
    A Civil Defence district / operational unit.

    Units may form a parent–child tree. A parent Unit In-Charge (for example
    ``Kolkata, HQ``) owns incidents for their own unit but may dispatch
    resources and download office-duty CSVs that include every descendant
    unit. Leaf units stay single-unit scoped.

    Meta.db_table keeps the historical table name ``personnel_unit`` so
    existing databases do not need a physical table rename when the model
    moved out of the personnel app.
    """

    # Official name as it appears in source registers (unique statewide).
    name = models.CharField(
        _("Unit Name"),
        max_length=120,
        unique=True,
        help_text=_("Official district / unit name (e.g. ALIPURDUAR)"),
    )

    # URL-safe short code used in paths and auto-generated incident numbers.
    slug = models.SlugField(
        _("Slug"),
        max_length=60,
        unique=True,
        help_text=_("Auto-generated URL-safe identifier (e.g. alipurduar)"),
    )

    # Optional free-text notes about the unit.
    description = models.TextField(_("Description"), blank=True, default="")

    # Self-referential FK: HQ can manage several child units.
    # PROTECT blocks deleting a parent while children still point at it.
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
        # Keep the original physical table so migrations are state-only.
        db_table = "personnel_unit"

    def __str__(self) -> str:
        return self.name

    def managed_unit_ids(self) -> list[int]:
        """
        Return this unit's primary key plus every descendant's pk.

        Walks the tree breadth-first so deep nesting works without recursion
        limits. Leaf units return ``[self.pk]`` only.

        Results are cached and invalidated whenever any Unit is saved or
        deleted — see ``personnel.selection_cache``.
        """
        # Import locally to avoid a hard circular import at module load time
        # (selection_cache lives in personnel and may import Unit lazily).
        from civil_defence_app.personnel.selection_cache import (
            get_or_set_managed_unit_ids,
        )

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
