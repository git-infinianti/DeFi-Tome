from django.apps import AppConfig


class QuiberyConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'Quibery'
    verbose_name = 'Quibery'

    def ready(self):
        # A quib can work as a clerk here, live in a town or work for a company, but only one of them at a time.
        from Exchange import work as exchange_work
        from Frontier import wharf
        from Quibloom import places
        from .clerks import why_busy
        wharf.KEPT_BY_OTHERS.append(why_busy)
        exchange_work.KEPT_BY_OTHERS.append(why_busy)
        places.KEPT_BY_OTHERS.append(why_busy)
