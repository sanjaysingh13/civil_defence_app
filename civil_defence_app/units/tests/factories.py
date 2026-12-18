"""
UnitFactory lives with the units app; incidents.tests.factories re-exports it
so older test imports keep working.
"""

from factory import LazyAttribute
from factory import Sequence
from factory.django import DjangoModelFactory

from civil_defence_app.units.models import Unit


class UnitFactory(DjangoModelFactory[Unit]):
    """
    Creates a Unit (district).  The slug is derived from the name so both
    fields remain consistent and URL-safe without manual effort.

    Sequence() appends an incrementing integer to the name to guarantee
    uniqueness across test runs — important because Unit.name has unique=True.
    """

    name = Sequence(lambda n: f"TEST DISTRICT {n}")
    slug = LazyAttribute(lambda o: o.name.lower().replace(" ", "-"))

    class Meta:
        model = Unit
        django_get_or_create = ["name"]
