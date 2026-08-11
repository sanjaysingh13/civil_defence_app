"""
Cache helpers for unit-tree scope and autocomplete search.

Uses the default Django cache (LocMem in local, Redis in production).

Two layers:
  1. ``managed_unit_ids`` — tree walks; version-bumped whenever any Unit is saved
     or deleted so parent/child edits invalidate every cached tree.
  2. Autocomplete search results — short TTL (~60s). Stale results for a minute
     after a volunteer/equipment/vehicle edit are acceptable for typeahead.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.core.cache import cache

# Version key bumped on Unit save/delete. Included in managed_unit_ids cache keys
# so one incr invalidates every unit's cached descendant list without delete_many.
UNIT_TREE_VERSION_KEY = "personnel:unit_tree_version"

# Autocomplete results live briefly — typing repeats the same prefixes often.
AUTOCOMPLETE_CACHE_TTL = 60

# Managed-id lists are stable unless the tree changes; version bump handles that.
MANAGED_IDS_CACHE_TTL = 3600


def unit_tree_version() -> int:
    """
    Return the current unit-tree cache generation.

    Missing key → 0 (first request after cache flush).
    """
    raw = cache.get(UNIT_TREE_VERSION_KEY)
    if raw is None:
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def bump_unit_tree_version() -> None:
    """
    Invalidate all cached ``managed_unit_ids`` lists.

    Called from Unit post_save / post_delete. Uses incr when possible; falls
    back to set(1) when the key is missing (LocMem / Redis after flush).
    """
    try:
        cache.incr(UNIT_TREE_VERSION_KEY)
    except ValueError:
        # Key missing — seed it so the next managed_unit_ids call uses v1.
        cache.set(UNIT_TREE_VERSION_KEY, 1, timeout=None)


def managed_unit_ids_cache_key(unit_pk: int) -> str:
    """Build a versioned cache key for one unit's managed pk list."""
    return f"personnel:managed_unit_ids:v{unit_tree_version()}:{unit_pk}"


def get_or_set_managed_unit_ids(unit_pk: int, compute: Callable[[], list[int]]) -> list[int]:
    """
    Return cached managed-unit pks for ``unit_pk``, computing on miss.

    ``compute`` must return a plain list of ints (JSON/pickle-safe).
    """
    key = managed_unit_ids_cache_key(unit_pk)
    cached = cache.get(key)
    if cached is not None:
        return list(cached)
    ids = list(compute())
    cache.set(key, ids, timeout=MANAGED_IDS_CACHE_TTL)
    return ids


def autocomplete_cache_key(
    kind: str,
    *,
    statewide: bool,
    unit_pk: int | None,
    query: str,
    limit: int,
) -> str:
    """
    Build a cache key for one autocomplete response.

    Scope is ``admin`` or ``unit:<pk>`` so UIC results never leak across units.
    Query is lower-cased and truncated so near-identical keystrokes share a key.
    """
    scope = "admin" if statewide else f"unit:{unit_pk or 0}"
    q_norm = (query or "").strip().lower()[:64]
    return f"personnel:ac:{kind}:{scope}:l{limit}:{q_norm}"


def get_or_set_autocomplete(
    kind: str,
    *,
    statewide: bool,
    unit_pk: int | None,
    query: str,
    limit: int,
    compute: Callable[[], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """
    Return cached autocomplete rows for ``kind``, computing on miss.

    Empty queries are not cached (callers should return [] before calling).
    """
    key = autocomplete_cache_key(
        kind,
        statewide=statewide,
        unit_pk=unit_pk,
        query=query,
        limit=limit,
    )
    cached = cache.get(key)
    if cached is not None:
        return list(cached)
    rows = list(compute())
    cache.set(key, rows, timeout=AUTOCOMPLETE_CACHE_TTL)
    return rows
