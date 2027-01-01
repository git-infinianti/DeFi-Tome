from django.apps import AppConfig


class ExchangeConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'Exchange'
    verbose_name = 'Quib Exchange'

    def ready(self):
        # A quib at work stays in its owner's wallet. It can't move into a town or a game of Quibloom until it rests.
        from Frontier import wharf
        from Quibloom import places
        from .work import why_busy
        wharf.KEPT_BY_OTHERS.append(why_busy)
        places.KEPT_BY_OTHERS.append(why_busy)
