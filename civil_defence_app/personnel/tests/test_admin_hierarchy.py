"""Admin tests for the Unit hierarchy manager (two listboxes)."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.personnel.models import Unit

User = get_user_model()

HIERARCHY_URL = reverse("admin:personnel_unit_manage_hierarchy")
CHANGELIST_URL = reverse("admin:personnel_unit_changelist")


def _staff_client(client):
    """
    Log in a staff user with full Unit change permission.

    Django admin requires ``is_staff`` plus the model's change perm; a
    superuser satisfies both without wiring Group permissions in the test.
    """
    user = User.objects.create_superuser(
        username="hierarchy_admin",
        email="hierarchy@example.com",
        password="testpass123",
    )
    client.force_login(user)
    return client


@pytest.mark.django_db
def test_hierarchy_page_renders_listboxes(client):
    """GET shows both unit listboxes and the changelist shortcut."""
    UnitFactory.create(name="Admin HQ")
    UnitFactory.create(name="Admin CSA")
    response = _staff_client(client).get(HIERARCHY_URL)
    assert response.status_code == 200
    body = response.content.decode()
    assert "id_parent" in body
    assert "id_child" in body
    assert "Set parent" in body
    assert "Remove parent" in body


@pytest.mark.django_db
def test_changelist_links_to_hierarchy_manager(client):
    """Unit changelist exposes the Manage hierarchy tool button."""
    response = _staff_client(client).get(CHANGELIST_URL)
    assert response.status_code == 200
    assert HIERARCHY_URL in response.content.decode()


@pytest.mark.django_db
def test_set_parent_via_admin_form(client):
    """POST action=set writes child.parent and redirects."""
    hq = UnitFactory.create(name="Form HQ")
    csa = UnitFactory.create(name="Form CSA")
    response = _staff_client(client).post(
        HIERARCHY_URL,
        {"parent": str(hq.pk), "child": str(csa.pk), "action": "set"},
    )
    assert response.status_code == 302
    csa.refresh_from_db()
    assert csa.parent_id == hq.pk


@pytest.mark.django_db
def test_remove_parent_via_admin_form(client):
    """POST action=remove clears the link when parent+child match."""
    hq = UnitFactory.create(name="Remove HQ")
    csa = UnitFactory.create(name="Remove CSA", parent=hq)
    response = _staff_client(client).post(
        HIERARCHY_URL,
        {"parent": str(hq.pk), "child": str(csa.pk), "action": "remove"},
    )
    assert response.status_code == 302
    csa.refresh_from_db()
    assert csa.parent_id is None


@pytest.mark.django_db
def test_remove_requires_matching_parent(client):
    """Remove with the wrong parent selected leaves the link intact."""
    hq = UnitFactory.create(name="Match HQ")
    other = UnitFactory.create(name="Match Other")
    csa = UnitFactory.create(name="Match CSA", parent=hq)
    response = _staff_client(client).post(
        HIERARCHY_URL,
        {"parent": str(other.pk), "child": str(csa.pk), "action": "remove"},
    )
    assert response.status_code == 200
    csa.refresh_from_db()
    assert csa.parent_id == hq.pk


@pytest.mark.django_db
def test_set_rejects_cycle(client):
    """Setting a descendant as parent of its ancestor must fail."""
    hq = UnitFactory.create(name="Cycle Admin HQ")
    csa = UnitFactory.create(name="Cycle Admin CSA", parent=hq)
    response = _staff_client(client).post(
        HIERARCHY_URL,
        {"parent": str(csa.pk), "child": str(hq.pk), "action": "set"},
    )
    assert response.status_code == 200
    hq.refresh_from_db()
    assert hq.parent_id is None
    assert Unit.objects.get(pk=csa.pk).parent_id == hq.pk
