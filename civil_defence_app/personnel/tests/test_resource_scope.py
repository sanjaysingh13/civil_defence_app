"""
Tests for shared equipment / vehicle selection scoping.
"""

import pytest

from civil_defence_app.incidents.tests.factories import AdminUserFactory
from civil_defence_app.incidents.tests.factories import EquipmentFactory
from civil_defence_app.incidents.tests.factories import UICUserFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VehicleFactory
from civil_defence_app.personnel.resource_scope import available_vehicles_queryset
from civil_defence_app.personnel.resource_scope import functional_equipment_queryset
from civil_defence_app.personnel.resource_scope import resources_for_user

pytestmark = pytest.mark.django_db


class TestFunctionalEquipmentQueryset:
    def test_statewide_includes_all_units(self):
        ua = UnitFactory.create()
        ub = UnitFactory.create()
        ea = EquipmentFactory.create(unit=ua, status="OK")
        eb = EquipmentFactory.create(unit=ub, status="OK")
        pks = set(
            functional_equipment_queryset(statewide=True).values_list("pk", flat=True),
        )
        assert ea.pk in pks
        assert eb.pk in pks

    def test_managed_tree_excludes_siblings(self):
        hq = UnitFactory.create(name="Equip HQ")
        child = UnitFactory.create(name="Equip Child", parent=hq)
        other = UnitFactory.create(name="Equip Other")
        e_hq = EquipmentFactory.create(unit=hq, status="OK")
        e_child = EquipmentFactory.create(unit=child, status="OK")
        e_other = EquipmentFactory.create(unit=other, status="OK")
        pks = set(
            functional_equipment_queryset(statewide=False, unit=hq).values_list(
                "pk",
                flat=True,
            ),
        )
        assert e_hq.pk in pks
        assert e_child.pk in pks
        assert e_other.pk not in pks


class TestAvailableVehiclesQueryset:
    def test_statewide_includes_all_units(self):
        ua = UnitFactory.create()
        ub = UnitFactory.create()
        va = VehicleFactory.create(unit=ua, status="AVAILABLE")
        vb = VehicleFactory.create(unit=ub, status="AVAILABLE")
        pks = set(
            available_vehicles_queryset(statewide=True).values_list("pk", flat=True),
        )
        assert va.pk in pks
        assert vb.pk in pks


class TestResourcesForUser:
    def test_admin_gets_statewide_pools(self):
        admin = AdminUserFactory.create()
        other = UnitFactory.create()
        equip = EquipmentFactory.create(unit=other, status="OK")
        vehicle = VehicleFactory.create(unit=other, status="AVAILABLE")
        eq_qs, veh_qs = resources_for_user(admin)
        assert equip in eq_qs
        assert vehicle in veh_qs

    def test_uic_gets_managed_tree_only(self):
        hq = UnitFactory.create()
        other = UnitFactory.create()
        uic = UICUserFactory.create(unit=hq)
        local = EquipmentFactory.create(unit=hq, status="OK")
        foreign = EquipmentFactory.create(unit=other, status="OK")
        eq_qs, _veh_qs = resources_for_user(uic, unit=hq)
        assert local in eq_qs
        assert foreign not in eq_qs
