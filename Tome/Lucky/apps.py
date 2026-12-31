from django.apps import AppConfig


class LuckyConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'Lucky'
    verbose_name = 'Casino games'

    def ready(self):
        # Registers how to take back a payment that never happened.
        from . import bank  # noqa: F401
        # Answers players of other copies who come over the relays.
        from . import over  # noqa: F401
