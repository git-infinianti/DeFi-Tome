"""Additive Counting House service charges in its confirmed ordinary main asset.

Only new service creation calls this module. A quote binds the visible amount,
asset, destination and network to the submitted form, including zero-fee forms.
The transfer is part of the service's existing AtomicTransaction, not a separate
payment and never the administrative owner token.
"""
from dataclasses import dataclass
from hashlib import sha256
import json

from decouple import config
from django.conf import settings

from Tome.rpc_client import get_current_network_mode
from .chain import ChainError
from .issuer import get_issuer
from .models import ChainAction


@dataclass(frozen=True)
class ServiceFee:
    network: str
    coin: str = ''
    address: str = ''
    amount: int = 0

    @property
    def token(self):
        fields = (self.network, self.coin, self.address, self.amount)
        return sha256(json.dumps(fields, separators=(',', ':')).encode()).hexdigest()

    @property
    def description(self):
        if self.amount:
            return f'Additional service fee: {self.amount} {self.coin} to the Counting House treasury ({self.address}).'
        return 'No additional main-asset service fee.'

    def check(self, submitted):
        # None is for internal Python callers, not the web form. Web views pass
        # an empty string for an omitted field. Old forms may proceed only
        # where there is still no fee; never charge a fee they did not show.
        if submitted is not None and (submitted != self.token and (submitted or self.amount)):
            raise ChainError('The main-asset service fee or network changed. Review the current fee and submit again.')
        return self

    def details(self):
        return {'root_service_fee': {'asset': self.coin, 'amount': str(self.amount), 'treasury': self.address}} if self.amount else {}

    def add_to(self, build):
        if self.amount:
            build.move(build.payer, self.address, self.coin, self.amount)


def quote(issuer=None):
    network = get_current_network_mode()
    key = f'ROOT_SERVICE_FEE_{network.upper()}'
    amount = getattr(settings, key, None)
    if amount is None:
        try:
            amount = config(key, default=1, cast=int)
        except (TypeError, ValueError) as exc:
            raise ChainError('The main-asset service fee is not configured correctly.') from exc
    if not isinstance(amount, int) or not 0 <= amount <= 21_000_000_000:
        raise ChainError('The main-asset service fee is not configured correctly.')
    issuer = issuer or get_issuer()
    if not issuer or (issuer.action and issuer.action.status != ChainAction.STATUS_CONFIRMED):
        return ServiceFee(network)
    if issuer.treasury.network_mode != network:
        raise ChainError('The Counting House treasury belongs to another network.')
    return ServiceFee(network, issuer.root_name, issuer.treasury.address, amount)


def confirmation(request):
    """Name the current fee in the password prompt; stale forms cannot charge it."""
    try:
        current = quote()
        current.check(request.POST.get('root_service_fee', ''))
        return current.description
    except ChainError as exc:
        return str(exc)
