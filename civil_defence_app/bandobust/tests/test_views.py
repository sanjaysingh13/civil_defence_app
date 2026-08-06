"""
Tests for Bandobust create / lock / unlock / edit permissions.
"""

from __future__ import annotations

from datetime import date

import pytest
from django.test import Client
from django.urls import reverse

from civil_defence_app.bandobust.models import BandobustAssignment
from civil_defence_app.bandobust.models import BandobustDuty
from civil_defence_app.bandobust.permissions import can_change_bandobust
from civil_defence_app.bandobust.permissions import can_unlock_bandobust
from civil_defence_app.incidents.tests.factories import AdminUserFactory
from civil_defence_app.incidents.tests.factories import UICUserFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory

pytestmark = pytest.mark.django_db


def _login(user) -> Client:
    c = Client()
    c.login(username=user.username, password="testpass123")
    return c


class TestBandobustCreateAndLock:
    create_url = reverse("bandobust:bandobust-create")

    def test_uic_create_locks_record(self):
        """UIC create succeeds and leaves the Bandobust locked."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit, is_active=True)
        client = _login(uic)
        r = client.post(
            self.create_url,
            {
                "title": "Gangasagar temple duty",
                "location_text": "Sagar Island",
                "start_date": "2026-01-09",
                "end_date": "2026-01-16",
                "volunteers": [str(vol.pk)],
            },
        )
        assert r.status_code == 302
        duty = BandobustDuty.objects.get()
        assert duty.is_locked is True
        assert duty.title == "Gangasagar temple duty"
        assert duty.start_date == date(2026, 1, 9)
        assert duty.end_date == date(2026, 1, 16)
        assert BandobustAssignment.objects.filter(
            bandobust=duty,
            volunteer=vol,
        ).exists()
        # Assignment audit: who detailed this volunteer.
        assert BandobustAssignment.objects.get(bandobust=duty, volunteer=vol).assigned_by_id == uic.pk
        # UIC cannot edit while locked.
        assert can_change_bandobust(uic, duty) is False
        assert can_unlock_bandobust(uic, duty) is False

    def test_admin_may_assign_volunteer_from_other_unit(self):
        """Admin statewide volunteer pool — owning unit A, volunteer from unit B."""
        unit_a = UnitFactory.create(name="Bandobust Owning")
        unit_b = UnitFactory.create(name="Bandobust Other")
        admin = AdminUserFactory.create()
        vol_b = VolunteerFactory.create(unit=unit_b, is_active=True)
        r = _login(admin).post(
            self.create_url,
            {
                "unit": unit_a.pk,
                "title": "HQ multi-unit Bandobust",
                "start_date": "2026-05-01",
                "end_date": "2026-05-02",
                "volunteers": [str(vol_b.pk)],
            },
        )
        assert r.status_code == 302
        duty = BandobustDuty.objects.get(title="HQ multi-unit Bandobust")
        assert duty.unit_id == unit_a.pk
        assignment = BandobustAssignment.objects.get(bandobust=duty, volunteer=vol_b)
        assert assignment.assigned_by_id == admin.pk

    def test_admin_may_assign_equipment_from_other_unit(self):
        """Admin statewide equipment pool — owning unit A, gear from unit B."""
        from civil_defence_app.equipment.models import BandobustEquipment
        from civil_defence_app.incidents.tests.factories import EquipmentFactory

        unit_a = UnitFactory.create(name="Bandobust Equip Own")
        unit_b = UnitFactory.create(name="Bandobust Equip Other")
        admin = AdminUserFactory.create()
        vol = VolunteerFactory.create(unit=unit_a, is_active=True)
        equip_b = EquipmentFactory.create(unit=unit_b, status="OK")
        r = _login(admin).post(
            self.create_url,
            {
                "unit": unit_a.pk,
                "title": "HQ multi-unit gear",
                "start_date": "2026-05-10",
                "end_date": "2026-05-11",
                "volunteers": [str(vol.pk)],
                "equipment_items": [str(equip_b.pk)],
            },
        )
        assert r.status_code == 302
        duty = BandobustDuty.objects.get(title="HQ multi-unit gear")
        assert BandobustEquipment.objects.filter(
            bandobust=duty,
            equipment=equip_b,
        ).exists()

    def test_uic_cannot_assign_equipment_outside_managed_tree(self):
        from civil_defence_app.incidents.tests.factories import EquipmentFactory

        unit = UnitFactory.create()
        other = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit, is_active=True)
        foreign_equip = EquipmentFactory.create(unit=other, status="OK")
        r = _login(uic).post(
            self.create_url,
            {
                "title": "Gear out of scope",
                "start_date": "2026-06-10",
                "end_date": "2026-06-11",
                "volunteers": [str(vol.pk)],
                "equipment_items": [str(foreign_equip.pk)],
            },
        )
        # Invalid equipment PK → form redisplays (200), duty not created.
        assert r.status_code == 200
        assert not BandobustDuty.objects.filter(title="Gear out of scope").exists()

    def test_uic_cannot_assign_volunteer_outside_managed_tree(self):
        unit = UnitFactory.create()
        other = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        foreign = VolunteerFactory.create(unit=other, is_active=True)
        r = _login(uic).post(
            self.create_url,
            {
                "title": "Out of scope",
                "start_date": "2026-06-01",
                "end_date": "2026-06-02",
                "volunteers": [str(foreign.pk)],
            },
        )
        assert r.status_code == 200
        assert not BandobustDuty.objects.filter(title="Out of scope").exists()

    def test_uic_may_assign_descendant_unit_volunteer(self):
        hq = UnitFactory.create(name="Bandobust HQ")
        child = UnitFactory.create(name="Bandobust Child", parent=hq)
        uic = UICUserFactory.create(unit=hq)
        vol = VolunteerFactory.create(unit=child, is_active=True)
        r = _login(uic).post(
            self.create_url,
            {
                "title": "Parent tree duty",
                "start_date": "2026-07-01",
                "end_date": "2026-07-02",
                "volunteers": [str(vol.pk)],
            },
        )
        assert r.status_code == 302
        duty = BandobustDuty.objects.get(title="Parent tree duty")
        assert duty.unit_id == hq.pk
        assert BandobustAssignment.objects.filter(bandobust=duty, volunteer=vol).exists()

    def test_uic_cannot_open_edit_while_locked(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit)
        duty = BandobustDuty.objects.create(
            unit=unit,
            title="Locked fest",
            start_date=date(2026, 2, 1),
            end_date=date(2026, 2, 3),
            created_by=uic,
            is_locked=True,
        )
        BandobustAssignment.objects.create(
            bandobust=duty,
            volunteer=vol,
            assigned_by=uic,
        )
        r = _login(uic).get(reverse("bandobust:bandobust-edit", kwargs={"pk": duty.pk}))
        assert r.status_code == 302
        assert reverse("bandobust:bandobust-detail", kwargs={"pk": duty.pk}) in r["Location"]

    def test_admin_unlock_edit_relock(self):
        """Admin unlocks, edits dates, then re-locks."""
        unit = UnitFactory.create()
        admin = AdminUserFactory.create()
        vol = VolunteerFactory.create(unit=unit)
        duty = BandobustDuty.objects.create(
            unit=unit,
            title="Fair duty",
            start_date=date(2026, 3, 1),
            end_date=date(2026, 3, 5),
            created_by=admin,
            is_locked=True,
        )
        BandobustAssignment.objects.create(
            bandobust=duty,
            volunteer=vol,
            assigned_by=admin,
        )
        assert can_unlock_bandobust(admin, duty) is True
        assert can_change_bandobust(admin, duty) is True

        client = _login(admin)
        unlock = client.post(
            reverse("bandobust:bandobust-unlock", kwargs={"pk": duty.pk}),
        )
        assert unlock.status_code == 302
        duty.refresh_from_db()
        assert duty.is_locked is False

        edit = client.post(
            reverse("bandobust:bandobust-edit", kwargs={"pk": duty.pk}),
            {
                "title": "Fair duty updated",
                "location_text": "Ground",
                "start_date": "2026-03-01",
                "end_date": "2026-03-07",
            },
        )
        assert edit.status_code == 302
        duty.refresh_from_db()
        assert duty.title == "Fair duty updated"
        assert duty.end_date == date(2026, 3, 7)

        lock = client.post(
            reverse("bandobust:bandobust-lock", kwargs={"pk": duty.pk}),
        )
        assert lock.status_code == 302
        duty.refresh_from_db()
        assert duty.is_locked is True

    def test_list_and_detail_authenticated(self):
        unit = UnitFactory.create()
        admin = AdminUserFactory.create()
        duty = BandobustDuty.objects.create(
            unit=unit,
            title="List me",
            start_date=date(2026, 4, 1),
            end_date=date(2026, 4, 2),
            created_by=admin,
            is_locked=True,
        )
        client = _login(admin)
        assert client.get(reverse("bandobust:bandobust-list")).status_code == 200
        detail = client.get(
            reverse("bandobust:bandobust-detail", kwargs={"pk": duty.pk}),
        )
        assert detail.status_code == 200
        assert b"List me" in detail.content
