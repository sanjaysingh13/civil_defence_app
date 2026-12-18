from django.apps import AppConfig


class UnitsConfig(AppConfig):
    """
    AppConfig for the Units domain.

    Units are organisational containers shared by personnel, incidents,
    training, bandobust, equipment, and fleet. Keeping them in their own
    app avoids implying that a Unit "belongs" only to the personnel roster.
    """

    # Default primary-key field type for models that omit an explicit PK.
    default_auto_field = "django.db.models.BigAutoField"
    # Python import path Django uses in INSTALLED_APPS.
    name = "civil_defence_app.units"
    # Short label used in migrations / content types (app_label = "units").
    label = "units"
    verbose_name = "Units"

    def ready(self):
        # Import signal handlers so Unit save/delete bumps the managed-ids cache
        # (same behaviour as when Unit lived under personnel).
        from civil_defence_app.units import signals  # noqa: F401
