"""Object-level authorization rules for personnel office-duty CSV create.

Office duty has no separate update/delete UI: monthly day counts are created
by CSV upload and only *shown* on the volunteer service log. Create rules
match incident dispatch: application ``ADMIN`` is unrestricted; a Unit
In-Charge may create only for their assigned unit.

When that assigned unit has children (parent–child tree), the CSV builder
and upload parser automatically include descendant personnel. Authorization
still keys off the UIC's own unit — subunits keep their own single-unit
downloads.
"""

from civil_defence_app.users.models import UserRole


def is_personnel_admin(user) -> bool:
    """Return whether an authenticated user has the application ADMIN role."""
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "role", None) == UserRole.ADMIN,
    )


def can_create_office_duty(user, unit) -> bool:
    """
    Return whether the user may upload/download office-duty CSV for ``unit``.

    Django ``is_superuser`` is intentionally ignored here so operational access
    follows the same ``role`` field used for incident CRUD. A parent UIC
    downloads against their HQ unit; the file contents expand to descendants
    inside the CSV helpers, not via this permission check.
    """
    if not getattr(user, "is_authenticated", False) or unit is None:
        return False
    if is_personnel_admin(user):
        return True
    return bool(
        getattr(user, "role", None) == UserRole.UNIT_IN_CHARGE
        and getattr(user, "unit_id", None) == unit.pk,
    )


def can_access_office_duty_csv_workflow(user) -> bool:
    """
    Return whether the user may open the office-duty CSV hub at all.

    Admins may choose any unit on the form. UICs need an assigned unit so the
    form can pin create actions to that unit.
    """
    if is_personnel_admin(user):
        return True
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "role", None) == UserRole.UNIT_IN_CHARGE
        and getattr(user, "unit_id", None) is not None,
    )
