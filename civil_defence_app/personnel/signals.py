"""
Personnel signal handlers — keep selection caches coherent with Unit edits.
"""

from django.db.models.signals import post_delete
from django.db.models.signals import post_save
from django.dispatch import receiver

from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.selection_cache import bump_unit_tree_version


@receiver(post_save, sender=Unit)
@receiver(post_delete, sender=Unit)
def invalidate_managed_unit_ids_cache(sender, **kwargs):
    """
    Any Unit create/update/delete can change another unit's descendant list
    (e.g. re-parenting CSA under HQ). Bump the tree version so every cached
    ``managed_unit_ids`` entry misses on the next read.
    """
    bump_unit_tree_version()
