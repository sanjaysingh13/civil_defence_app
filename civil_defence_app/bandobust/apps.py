from django.apps import AppConfig


class BandobustConfig(AppConfig):
    """
    Bandobust is prior event deployment (fairs, festivals, dignitary visits)
    used for manpower audit. Days served come from the inclusive start–end
    date range — not from incident duration.
    """

    name = "civil_defence_app.bandobust"
    verbose_name = "Bandobust"
