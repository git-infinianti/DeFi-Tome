"""Whether the coins that the site makes can be added to later (reissuable), decided once for the whole site.

By default they can: while testing, the site's admins may need to add coins or change a coin's metadata, and Evrmore only
allows either on a reissuable coin. An admin can make new coins fixed in Settings instead. Evrmore can turn a reissuable
coin into a fixed one later, but never the other way round, so the setting only decides for coins made after it changes.

Where a form lets the creator choose, its box starts from this setting and the creator's choice wins.
Coins that must stay reissuable for a feature to work, such as a Quib Exchange company's coin, don't ask.
"""
import logging

from django.db import DatabaseError, transaction
from django.utils import timezone

from .models import NewCoinSupply

logger = logging.getLogger(__name__)

# The kinds of Evrmore asset that can be reissuable at all. One-of-a-kind items, channels and badges never can.
KINDS = ('main', 'sub', 'restricted')


def current():
    """The setting's row, or None when nobody has changed it."""
    return NewCoinSupply.objects.filter(pk=1).select_related('changed_by').first()


def new_coins_reissuable():
    """Whether a new coin should be reissuable. True unless an admin made new coins fixed.

    A database that can't be read changes nothing: the coin is made reissuable, which can still be undone on the network.
    """
    try:
        return not NewCoinSupply.objects.filter(pk=1, fixed=True).exists()
    except DatabaseError:
        logger.warning('The setting for new coins could not be read, so new coins are reissuable.', exc_info=True)
        return True


def set_fixed(fixed, user, reason=''):
    """Like every rule of the site's money, the change is a line of the money record first (Chain/ledger.py).

    Raises ledger.RecordUnavailable, and changes nothing, when file storage is off.
    """
    from Chain import ledger
    before = 'fixed' if not new_coins_reissuable() else 'reissuable'
    after = 'fixed' if fixed else 'reissuable'
    statement = None
    if before != after:
        statement = ledger.prepare(
            ledger.RULE, place='site', by=ledger.ADMIN, what='Whether new coins of the site can be added to later',
            rule='new_coin_supply', before=before, after=after, reason=reason, required=True,
        )
    with transaction.atomic():
        row, _created = NewCoinSupply.objects.select_for_update().get_or_create(pk=1)
        row.fixed, row.changed_by, row.changed_at = bool(fixed), user, timezone.now()
        row.save()
        if statement:
            statement.write()
    logger.warning('User %s made new coins %s.', getattr(user, 'pk', None), 'fixed' if fixed else 'reissuable')
    return row


def more_can_be_made_text(reissuable):
    """What the metadata and the pages say about the supply of a new coin."""
    return (
        'Whoever holds its owner token can make more of it or change its details, and can also give that up for good.'
        if reissuable else 'No more can ever be made.'
    )


def supply_help(where):
    """The help text under "How many to make" on a form that makes a new coin. where: a sentence on where they go."""
    return f'{where} ' + ('The site can make more later.' if new_coins_reissuable() else 'No more can ever be made.')
