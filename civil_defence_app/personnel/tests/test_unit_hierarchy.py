"""Tests for the Unit parent–child tree and managed-unit scope helpers."""

import pytest
from django.core.exceptions import ValidationError

from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.personnel.models import Unit


@pytest.mark.django_db
def test_leaf_unit_managed_ids_are_only_self():
    """
    Ordinary districts have no parent and no children.

    ``managed_unit_ids`` must therefore return exactly that unit's pk so
    existing single-unit UIC behaviour stays unchanged.
    """
    unit = UnitFactory.create(name="ALIPURDUAR SCOPE")
    assert unit.managed_unit_ids() == [unit.pk]
    assert list(unit.managed_units().values_list("pk", flat=True)) == [unit.pk]


@pytest.mark.django_db
def test_parent_managed_ids_include_self_and_children():
    """
    A parent HQ's scope is itself plus every direct child.

    Grandchildren are also included by the breadth-first walk — verified with
    one nested child below.
    """
    hq = UnitFactory.create(name="Kolkata, HQ Scope")
    csa = UnitFactory.create(name="KOLKATA (CSA) Scope", parent=hq)
    nsa = UnitFactory.create(name="KOLKATA (NSA) Scope", parent=hq)
    # Nested under CSA to prove descendants deeper than one level work.
    nested = UnitFactory.create(name="KOLKATA Nested Scope", parent=csa)

    ids = set(hq.managed_unit_ids())
    assert ids == {hq.pk, csa.pk, nsa.pk, nested.pk}

    # Child UIC scope must NOT climb to siblings or the parent.
    assert set(csa.managed_unit_ids()) == {csa.pk, nested.pk}
    assert set(nsa.managed_unit_ids()) == {nsa.pk}


@pytest.mark.django_db
def test_unit_clean_rejects_self_parent():
    """A unit cannot list itself as its parent."""
    unit = UnitFactory.create(name="Self Parent Guard")
    unit.parent = unit
    with pytest.raises(ValidationError):
        unit.full_clean()


@pytest.mark.django_db
def test_unit_clean_rejects_cycle_via_descendant():
    """
    Making an ancestor the child of a descendant would create a cycle.

    Example blocked here: HQ → CSA, then try to set HQ.parent = CSA.
    """
    hq = UnitFactory.create(name="Cycle HQ")
    child = UnitFactory.create(name="Cycle Child", parent=hq)
    hq.parent = child
    with pytest.raises(ValidationError):
        hq.full_clean()


@pytest.mark.django_db
def test_kolkata_style_names_can_be_linked():
    """
    Smoke-test the exact production names used by the data migration.

    Does not run the migration itself — just proves the FK accepts the
    intended shape for ``Kolkata, HQ`` and its three subunits.
    """
    hq = UnitFactory.create(name="Kolkata, HQ")
    for child_name in ("KOLKATA (CSA)", "KOLKATA (NSA)", "KOLKATA (SSA)"):
        UnitFactory.create(name=child_name, parent=hq)
    assert Unit.objects.filter(parent=hq).count() == 3
    assert len(hq.managed_unit_ids()) == 4
