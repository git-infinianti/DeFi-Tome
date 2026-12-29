from django.apps import AppConfig


class QuibloomConfig(AppConfig):
    name = 'Quibloom'

    def ready(self):
        # Registers how to take back a payment that never happened.
        from . import coin  # noqa: F401
