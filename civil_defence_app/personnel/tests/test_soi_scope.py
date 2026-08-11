"""
Tests for SOI selection scoping and Soi.clean() User-role constraints.
"""

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from civil_defence_app.incidents.tests.factories import AdminUserFactory
from civil_defence_app.incidents.tests.factories import SoiFactory
from civil_defence_app.incidents.tests.factories import UICUserFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.personnel.models import Soi
from civil_defence_app.personnel.soi_scope import active_sois_queryset
from civil_defence_app.personnel.soi_scope import search_active_sois
from civil_defence_app.personnel.soi_scope import soi_autocomplete_label
from civil_defence_app.users.models import User
from civil_defence_app.users.models import UserRole

pytestmark = pytest.mark.django_db


def _login(user):
    client = Client()
    client.force_login(user)
    return client


class TestActiveSoisQueryset:
    def test_admin_sees_all_units(self):
        admin = AdminUserFactory.create()
        ua = UnitFactory.create()
        ub = UnitFactory.create()
        sa = SoiFactory.create(unit=ua)
        sb = SoiFactory.create(unit=ub)
        pks = set(active_sois_queryset(admin).values_list("pk", flat=True))
        assert sa.pk in pks
        assert sb.pk in pks

    def test_uic_includes_descendant_unit_sois(self):
        hq = UnitFactory.create(name="HQ Scope Soi")
        child = UnitFactory.create(name="Child Scope Soi", parent=hq)
        uic = UICUserFactory.create(unit=hq)
        soi_hq = SoiFactory.create(unit=hq, name="HqSoi")
        soi_child = SoiFactory.create(unit=child, name="ChildSoi")
        other = UnitFactory.create()
        soi_other = SoiFactory.create(unit=other, name="OtherSoi")
        pks = set(
            active_sois_queryset(uic, unit=hq).values_list("pk", flat=True),
        )
        assert soi_hq.pk in pks
        assert soi_child.pk in pks
        assert soi_other.pk not in pks

    def test_uic_without_unit_is_empty(self):
        uic = UICUserFactory.create(unit=None)
        assert list(active_sois_queryset(uic)) == []


class TestSearchActiveSois:
    def test_admin_label_includes_unit(self):
        admin = AdminUserFactory.create()
        unit = UnitFactory.create(name="Alpha Soi Unit")
        SoiFactory.create(unit=unit, name="SearchMeSoiAlpha")
        rows = search_active_sois(admin, "SearchMeSoiAlpha")
        assert len(rows) == 1
        assert "Alpha Soi Unit" in rows[0]["label"]

    def test_leaf_uic_label_omits_unit_when_single(self):
        unit = UnitFactory.create(name="Leaf Soi Only")
        uic = UICUserFactory.create(unit=unit)
        soi = SoiFactory.create(unit=unit, name="LeafOnlySoi")
        rows = search_active_sois(uic, "LeafOnly", unit=unit)
        assert len(rows) == 1
        assert rows[0]["label"] == soi_autocomplete_label(soi, show_unit=False)


class TestPersonnelSoiSearchView:
    url = reverse("personnel:soi-search")

    def test_uic_search_includes_descendant(self):
        hq = UnitFactory.create(name="Search Soi HQ")
        child = UnitFactory.create(name="Search Soi Child", parent=hq)
        uic = UICUserFactory.create(unit=hq)
        SoiFactory.create(unit=child, name="DescendantSoiXYZ")
        r = _login(uic).get(self.url, {"q": "DescendantSoi"})
        assert r.status_code == 200
        labels = " ".join(x["label"] for x in r.json()["results"])
        assert "DescendantSoiXYZ" in labels

    def test_admin_search_statewide(self):
        admin = AdminUserFactory.create()
        ua = UnitFactory.create()
        ub = UnitFactory.create()
        sa = SoiFactory.create(unit=ua, name="StatewideSoiAAA")
        sb = SoiFactory.create(unit=ub, name="StatewideSoiBBB")
        r = _login(admin).get(self.url, {"q": "StatewideSoi"})
        ids = {x["id"] for x in r.json()["results"]}
        assert sa.pk in ids
        assert sb.pk in ids


class TestSoiUserLinkClean:
    def test_rejects_volunteer_role_user(self):
        unit = UnitFactory.create()
        volunteer_user = User.objects.create_user(
            username="vol_login_soi_test",
            password="testpass123",
            role=UserRole.VOLUNTEER,
        )
        soi = Soi(
            unit=unit,
            name="Bad Link Soi",
            user=volunteer_user,
        )
        with pytest.raises(ValidationError) as exc:
            soi.full_clean()
        assert "user" in exc.value.message_dict

    def test_allows_uic_user_link(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        soi = Soi(unit=unit, name="Good Link Soi", user=uic)
        soi.full_clean()
        soi.save()
        assert soi.user_id == uic.pk
