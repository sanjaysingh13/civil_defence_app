"""
Tests for units list/detail views and legacy /personnel/units/ redirects.
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from civil_defence_app.incidents.tests.factories import SoiFactory
from civil_defence_app.incidents.tests.factories import UICUserFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory

pytestmark = pytest.mark.django_db


def _login(user) -> Client:
    c = Client()
    c.login(username=user.username, password="testpass123")
    return c


class TestUnitListView:
    url = reverse("units:unit-list")

    def test_unauthenticated_redirects(self):
        response = Client().get(self.url)
        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_authenticated_gets_200(self):
        uic = UICUserFactory.create()
        response = _login(uic).get(self.url)
        assert response.status_code == 200

    def test_unit_name_appears_in_list(self):
        uic = UICUserFactory.create()
        UnitFactory.create(name="DARJEELING")
        response = _login(uic).get(self.url)
        assert "DARJEELING" in response.content.decode()

    def test_volunteer_count_annotation(self):
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        VolunteerFactory.create(unit=unit, is_active=True)
        VolunteerFactory.create(unit=unit, is_active=True)
        VolunteerFactory.create(unit=unit, is_active=False)
        response = _login(uic).get(self.url)
        assert response.status_code == 200
        units_qs = response.context["units"]
        this_unit = next(u for u in units_qs if u.pk == unit.pk)
        assert this_unit.volunteer_count == 2


class TestUnitDetailDashboard:
    def test_authenticated_gets_200(self):
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        url = reverse("units:unit-detail", kwargs={"pk": unit.pk})
        response = _login(uic).get(url)
        assert response.status_code == 200

    def test_unit_name_in_detail(self):
        uic = UICUserFactory.create()
        unit = UnitFactory.create(name="COOCH BEHAR")
        url = reverse("units:unit-detail", kwargs={"pk": unit.pk})
        response = _login(uic).get(url)
        assert "COOCH BEHAR" in response.content.decode()

    def test_dashboard_summaries_not_full_roster(self):
        """
        Detail is a dashboard: active volunteer/SOI counts + roster links,
        without rendering every volunteer name as a roster table.
        """
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        VolunteerFactory.create(unit=unit, name="Unique Vol Alpha", is_active=True)
        VolunteerFactory.create(unit=unit, name="Unique Vol Beta", is_active=True)
        SoiFactory.create(unit=unit, name="Unique Soi Gamma", is_active=True)
        url = reverse("units:unit-detail", kwargs={"pk": unit.pk})
        response = _login(uic).get(url)
        assert response.status_code == 200
        dash = response.context["dashboard"]
        assert dash["personnel"]["volunteer_total"] == 2
        assert dash["personnel"]["soi_total"] == 1
        html = response.content.decode()
        # Roster links present; full name table rows are not the page purpose.
        assert reverse("personnel:volunteer-list") in html
        assert f"unit={unit.pk}" in html
        assert "Incidents — last 12 months" in html
        assert "Equipment by category" in html
        assert "Trainings organised" in html
        assert "Vehicles summary" in html
        assert "Bandobust — last 12 months" in html
        # Volunteer names should NOT dominate as a roster (no "View" column table).
        assert "Volunteers in this unit" not in html

    def test_nonexistent_unit_returns_404(self):
        uic = UICUserFactory.create()
        url = reverse("units:unit-detail", kwargs={"pk": 999999})
        response = _login(uic).get(url)
        assert response.status_code == 404


class TestLegacyPersonnelUnitRedirects:
    def test_list_redirects_to_units(self):
        uic = UICUserFactory.create()
        response = _login(uic).get("/personnel/units/")
        assert response.status_code == 301
        assert response["Location"] == reverse("units:unit-list")

    def test_detail_redirects_to_units(self):
        uic = UICUserFactory.create()
        unit = UnitFactory.create()
        response = _login(uic).get(f"/personnel/units/{unit.pk}/")
        assert response.status_code == 301
        assert response["Location"] == reverse(
            "units:unit-detail",
            kwargs={"pk": unit.pk},
        )
