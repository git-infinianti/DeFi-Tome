from django.apps import AppConfig


class ChainConfig(AppConfig):
    """The transactions that every part of the site shares: how they are built, signed, sent and followed.

    Its label stays Practice, the name of the practice area that it grew out of, because the tables in the database and the
    migrations of every other app know it by that label. Nobody sees it.
    """

    name = 'Chain'
    label = 'Practice'
    verbose_name = 'Transactions'
