"""EVR for new accounts: a pool on each network, and who is in line for it."""
from decimal import Decimal

from django.conf import settings
from django.db import models

from Practice.models import AMOUNT_FIELD, ChainAction, NetworkQuerySet, network_field
from Tome.rpc_client import NETWORK_MAINNET

USUAL_AMOUNT = Decimal(10)


class WelcomePool(models.Model):
    """What admins put in for new accounts on one network, and the terms. Get it with gifts.pool_here()."""

    network_mode = network_field()
    # An address of the site's own wallet that holds nothing else. Made when an admin first opens the page.
    vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, null=True, related_name='+')
    is_on = models.BooleanField()
    amount = models.DecimalField(**AMOUNT_FIELD, default=USUAL_AMOUNT)
    a_day = models.PositiveIntegerField()
    # Whether someone waited for more EVR in the pool when it was last looked at.
    is_low = models.BooleanField(default=False)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=('network_mode',), name='welcome_one_pool_per_network')]

    def __str__(self):
        return f'Welcome pool on {self.network_mode}'

    @property
    def coin(self):
        return 'EVR' if self.network_mode == NETWORK_MAINNET else 'test EVR'


class WelcomeGift(models.Model):
    """The place in line of one new account. It is paid once it has an action."""

    network_mode = network_field()
    # Kept when the account is deleted, so that the same mailbox can't come back for more.
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='welcome_gift')
    amount = models.DecimalField(**AMOUNT_FIELD, null=True)
    # Keyed hashes, set when it is paid. The addresses themselves are never copied.
    mailbox = models.CharField(max_length=64, blank=True)
    domain = models.CharField(max_length=64, blank=True, db_index=True)
    action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, null=True, related_name='+')
    # When enough EVR had come in from outside, see recovery_words.py.
    words_opened_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(
                fields=('network_mode', 'mailbox'), condition=~models.Q(mailbox=''), name='welcome_one_gift_per_mailbox',
            ),
        ]

    def __str__(self):
        return f'Welcome gift {self.pk} on {self.network_mode}'
