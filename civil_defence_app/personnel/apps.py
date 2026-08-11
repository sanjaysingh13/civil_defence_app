from django.apps import AppConfig


class PersonnelConfig(AppConfig):
    name = "civil_defence_app.personnel"

    def ready(self):
        # Import signal handlers so Unit save/delete bumps the managed-ids cache.
        from civil_defence_app.personnel import signals  # noqa: F401
