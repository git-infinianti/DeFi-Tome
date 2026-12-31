from django.apps import AppConfig


class ClubsConfig(AppConfig):
    name = 'Clubs'

    def ready(self):
        # So that other copies of the site can join clubs here.
        from . import sharing  # noqa: F401
