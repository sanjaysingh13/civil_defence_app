"""
Tests for selection_cache — managed_unit_ids + autocomplete short-TTL cache.
"""

import pytest
from django.core.cache import cache

from civil_defence_app.incidents.tests.factories import AdminUserFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory
from civil_defence_app.personnel.selection_cache import AUTOCOMPLETE_CACHE_TTL
from civil_defence_app.personnel.selection_cache import autocomplete_cache_key
from civil_defence_app.personnel.selection_cache import bump_unit_tree_version
from civil_defence_app.personnel.selection_cache import unit_tree_version
from civil_defence_app.personnel.volunteer_scope import search_active_volunteers

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


class TestManagedUnitIdsCache:
    def test_second_call_uses_cache(self):
        hq = UnitFactory.create(name="Cache HQ")
        child = UnitFactory.create(name="Cache Child", parent=hq)
        first = hq.managed_unit_ids()
        assert set(first) == {hq.pk, child.pk}
        # Second call must return the same list (from cache).
        assert hq.managed_unit_ids() == first

    def test_unit_save_bumps_version_and_refreshes(self):
        hq = UnitFactory.create(name="Bump HQ")
        assert hq.managed_unit_ids() == [hq.pk]
        before = unit_tree_version()
        # Adding a child fires post_save → bump_unit_tree_version.
        child = UnitFactory.create(name="Bump Child", parent=hq)
        assert unit_tree_version() > before
        assert set(hq.managed_unit_ids()) == {hq.pk, child.pk}

    def test_explicit_bump_invalidates(self):
        unit = UnitFactory.create(name="Explicit Bump")
        unit.managed_unit_ids()
        bump_unit_tree_version()
        # After bump, key changes; compute runs again but result is identical.
        assert unit.managed_unit_ids() == [unit.pk]


class TestAutocompleteCache:
    def test_repeated_search_hits_cache(self):
        admin = AdminUserFactory.create()
        VolunteerFactory.create(name="CacheableAlphaVol")
        key = autocomplete_cache_key(
            "volunteers",
            statewide=True,
            unit_pk=None,
            query="CacheableAlpha",
            limit=40,
        )
        assert cache.get(key) is None
        first = search_active_volunteers(admin, "CacheableAlpha")
        assert len(first) == 1
        assert cache.get(key) == first
        # Mutate cache to prove the second call returns the cached payload.
        poisoned = [{"id": 0, "label": "from-cache"}]
        cache.set(key, poisoned, timeout=AUTOCOMPLETE_CACHE_TTL)
        assert search_active_volunteers(admin, "CacheableAlpha") == poisoned
