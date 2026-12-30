from django.apps import AppConfig


class WelcomeConfig(AppConfig):
    name = 'Welcome'

    def ready(self):
        # Registers the line for new accounts, and how to take back a payment that never happened.
        from . import gifts  # noqa: F401
