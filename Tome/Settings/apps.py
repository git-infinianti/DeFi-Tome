from django.apps import AppConfig


class SettingsConfig(AppConfig):
    name = 'Settings'

    def ready(self):
        from .mail import introduce_by_public_name

        introduce_by_public_name()
