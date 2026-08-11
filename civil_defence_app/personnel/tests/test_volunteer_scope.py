"""
Tests for shared volunteer selection scoping (Admin statewide / UIC managed tree).
"""

import pytest
from django.test import Client
from django.urls import reverse

from civil_defence_app.incidents.tests.factories import AdminUserFactory
from civil_defence_app.incidents.tests.factories import UICUserFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory
from civil_defence_app.personnel.volunteer_scope import active_volunteers_queryset
from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin
from civil_defence_app.personnel.volunteer_scope import search_active_volunteers
from civil_defence_app.personnel.volunteer_scope import unit_has_statewide_selection_scope
from civil_defence_app.personnel.volunteer_scope import volunteer_autocomplete_label
from civil_defence_app.personnel.resource_scope import functional_equipment_queryset
from civil_defence_app.personnel.resource_scope import resources_for_user
from civil_defence_app.incidents.tests.factories import EquipmentFactory
from civil_defence_app.incidents.tests.factories import VehicleFactory

pytestmark = pytest.mark.django_db


def _login(user):
    client = Client()
    client.force_login(user)
    return client


class TestActiveVolunteersQueryset:
    def test_admin_sees_all_units(self):
        admin = AdminUserFactory.create()
        ua = UnitFactory.create()
        ub = UnitFactory.create()
        va = VolunteerFactory.create(unit=ua)
        vb = VolunteerFactory.create(unit=ub)
        pks = set(active_volunteers_queryset(admin).values_list("pk", flat=True))
        assert va.pk in pks
        assert vb.pk in pks

    def test_uic_includes_descendant_unit_volunteers(self):
        hq = UnitFactory.create(name="HQ Scope Vol")
        child = UnitFactory.create(name="Child Scope Vol", parent=hq)
        uic = UICUserFactory.create(unit=hq)
        vol_hq = VolunteerFactory.create(unit=hq, name="HqVol")
        vol_child = VolunteerFactory.create(unit=child, name="ChildVol")
        other = UnitFactory.create()
        vol_other = VolunteerFactory.create(unit=other, name="OtherVol")
        pks = set(
            active_volunteers_queryset(uic, unit=hq).values_list("pk", flat=True),
        )
        assert vol_hq.pk in pks
        assert vol_child.pk in pks
        assert vol_other.pk not in pks

    def test_uic_without_unit_is_empty(self):
        uic = UICUserFactory.create(unit=None)
        assert list(active_volunteers_queryset(uic)) == []


class TestSearchActiveVolunteers:
    def test_admin_label_includes_unit(self):
        admin = AdminUserFactory.create()
        unit = UnitFactory.create(name="Alpha Unit Scope")
        VolunteerFactory.create(unit=unit, name="SearchMeAlpha")
        rows = search_active_volunteers(admin, "SearchMeAlpha")
        assert len(rows) == 1
        assert "Alpha Unit Scope" in rows[0]["label"]

    def test_leaf_uic_label_omits_unit_when_single(self):
        unit = UnitFactory.create(name="Leaf Scope Only")
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit, name="LeafOnlyName")
        rows = search_active_volunteers(uic, "LeafOnly", unit=unit)
        assert len(rows) == 1
        assert rows[0]["label"] == volunteer_autocomplete_label(vol, show_unit=False)


class TestPersonnelVolunteerSearchView:
    url = reverse("personnel:volunteer-search")

    def test_uic_search_includes_descendant(self):
        hq = UnitFactory.create(name="Search HQ")
        child = UnitFactory.create(name="Search Child", parent=hq)
        uic = UICUserFactory.create(unit=hq)
        VolunteerFactory.create(unit=child, name="DescendantSearchXYZ")
        r = _login(uic).get(self.url, {"q": "DescendantSearch"})
        assert r.status_code == 200
        labels = " ".join(x["label"] for x in r.json()["results"])
        assert "DescendantSearchXYZ" in labels

    def test_admin_search_statewide(self):
        admin = AdminUserFactory.create()
        ua = UnitFactory.create()
        ub = UnitFactory.create()
        va = VolunteerFactory.create(unit=ua, name="StatewideAAA")
        vb = VolunteerFactory.create(unit=ub, name="StatewideBBB")
        r = _login(admin).get(self.url, {"q": "Statewide"})
        ids = {x["id"] for x in r.json()["results"]}
        assert va.pk in ids
        assert vb.pk in ids

    def test_ccdti_uic_search_statewide(self):
        """CCDTI UIC (slug ccdti) searches the same statewide pool as Admin."""
        ccdti = UnitFactory.create(name="CCDTI")
        assert ccdti.slug == "ccdti"
        uic = UICUserFactory.create(unit=ccdti)
        other = UnitFactory.create()
        vol = VolunteerFactory.create(unit=other, name="CcdtiSeesRemote")
        r = _login(uic).get(self.url, {"q": "CcdtiSeesRemote"})
        ids = {x["id"] for x in r.json()["results"]}
        assert vol.pk in ids


class TestCcdtiStatewideScope:
    def test_unit_matched_by_pk_and_slug(self):
        # Production CCDTI is pk 26; fixtures may only share the slug.
        assert unit_has_statewide_selection_scope(
            UnitFactory._meta.model(pk=26, name="Any", slug="other"),
        )
        ccdti = UnitFactory.create(name="CCDTI")
        assert unit_has_statewide_selection_scope(ccdti)

    def test_ccdti_uic_is_statewide_like_admin(self):
        ccdti = UnitFactory.create(name="CCDTI")
        uic = UICUserFactory.create(unit=ccdti)
        assert is_volunteer_selection_admin(uic) is True

        other = UnitFactory.create()
        remote_vol = VolunteerFactory.create(unit=other)
        remote_eq = EquipmentFactory.create(unit=other, status="OK")
        remote_veh = VehicleFactory.create(unit=other, status="AVAILABLE")

        vol_pks = set(active_volunteers_queryset(uic).values_list("pk", flat=True))
        assert remote_vol.pk in vol_pks

        eq_qs, veh_qs = resources_for_user(uic)
        assert remote_eq in eq_qs
        assert remote_veh in veh_qs

    def test_ordinary_uic_is_not_statewide(self):
        district = UnitFactory.create(name="Ordinary District")
        uic = UICUserFactory.create(unit=district)
        assert is_volunteer_selection_admin(uic) is False
        other = UnitFactory.create()
        remote = VolunteerFactory.create(unit=other)
        assert remote.pk not in set(
            active_volunteers_queryset(uic).values_list("pk", flat=True),
        )
