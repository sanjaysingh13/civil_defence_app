"""Object-level authorization for Bandobust detailment.

Mirrors incidents: Admin any unit; Unit In-Charge only their unit.
Locked records block UIC edits; Admin may unlock and edit.
"""

from civil_defence_app.users.models import UserRole

from .models import BandobustDuty


def is_bandobust_admin(user) -> bool:
    """Return whether an authenticated user has the application ADMIN role."""
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "role", None) == UserRole.ADMIN,
    )


def is_unit_in_charge_for(user, duty: BandobustDuty) -> bool:
    """Return whether a Unit In-Charge owns the Bandobust through their unit."""
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "role", None) == UserRole.UNIT_IN_CHARGE
        and getattr(user, "unit_id", None) is not None
        and user.unit_id == duty.unit_id,
    )


def can_create_bandobust(user, unit) -> bool:
    """Return whether the user may create a Bandobust for ``unit``."""
    if not getattr(user, "is_authenticated", False) or unit is None:
        return False
    if is_bandobust_admin(user):
        return True
    return bool(
        getattr(user, "role", None) == UserRole.UNIT_IN_CHARGE
        and getattr(user, "unit_id", None) == unit.pk,
    )


def can_view_bandobust(user, duty: BandobustDuty) -> bool:
    """Return whether the user may view a Bandobust (any authenticated user)."""
    return bool(getattr(user, "is_authenticated", False) and duty is not None)


def can_change_bandobust(user, duty: BandobustDuty) -> bool:
    """
    Return whether the user may edit fields / assignments / equipment.

    Locked records: Admin only. Unlocked: Admin or owning UIC.
    """
    if not getattr(user, "is_authenticated", False) or duty is None:
        return False
    if is_bandobust_admin(user):
        return True
    if duty.is_locked:
        return False
    return is_unit_in_charge_for(user, duty)


def can_unlock_bandobust(user, duty: BandobustDuty) -> bool:
    """Only Admin may unlock (or re-lock) a Bandobust record."""
    return is_bandobust_admin(user) and duty is not None


def can_delete_bandobust(user, duty: BandobustDuty) -> bool:
    """Admin may always delete; owning UIC only when unlocked."""
    if is_bandobust_admin(user):
        return True
    if duty is not None and duty.is_locked:
        return False
    return is_unit_in_charge_for(user, duty)
