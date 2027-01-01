from django.apps import AppConfig


class FrontierConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'Frontier'
    verbose_name = 'Quib Frontier'

    def ready(self):
        # Registers how to take back a payment that never happened, and answers the sites that guard a town.
        from . import bond_wharf, rune_wharf, wharf  # noqa: F401
