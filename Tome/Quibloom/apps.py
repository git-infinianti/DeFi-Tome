from django.apps import AppConfig


class QuibloomConfig(AppConfig):
    name = 'Quibloom'

    def ready(self):
        # Registers how to take back a payment or a move that never happened.
        from . import coin, families, quibs, retirement  # noqa: F401
