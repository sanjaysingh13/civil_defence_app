"""
Units app forms.

Currently only the admin hierarchy manager needs a dedicated form: two
listboxes to pick parent and child units for set/remove operations.
"""

from django import forms
from django.utils.translation import gettext_lazy as _

from civil_defence_app.units.models import Unit


class UnitHierarchyForm(forms.Form):
    """
    Pick one parent unit and one child unit for hierarchy set/remove.

    The admin view reads the clicked button (``action=set`` or ``action=remove``)
    from POST separately; this form only validates the two unit selections.
    Cycle detection runs later via ``Unit.full_clean()`` after assigning parent.
    """

    # size=16 turns the <select> into a scrollable listbox instead of a
    # one-line dropdown — easier when scanning many district names.
    parent = forms.ModelChoiceField(
        queryset=Unit.objects.order_by("name"),
        label=_("Parent unit"),
        empty_label=None,
        widget=forms.Select(
            attrs={"size": "16", "style": "width:100%; min-width:18rem;"},
        ),
        help_text=_("The HQ or supervising unit (e.g. Kolkata, HQ)."),
    )
    child = forms.ModelChoiceField(
        queryset=Unit.objects.order_by("name"),
        label=_("Child unit"),
        empty_label=None,
        widget=forms.Select(
            attrs={"size": "16", "style": "width:100%; min-width:18rem;"},
        ),
        help_text=_("The subunit that will report to the parent (e.g. KOLKATA (CSA))."),
    )

    def clean(self):
        """
        Reject the same unit in both boxes before the view touches the DB.

        Cycle detection (parent is already a descendant of child) lives on
        ``Unit.clean()`` and runs when the view calls ``child.full_clean()``.
        """
        cleaned = super().clean()
        parent = cleaned.get("parent")
        child = cleaned.get("child")
        if parent is not None and child is not None and parent.pk == child.pk:
            raise forms.ValidationError(
                _("Parent and child must be two different units."),
            )
        return cleaned
