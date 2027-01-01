"""The fee that the market takes for a company, as a part of each trade.

Only trades of its coin for EVR that are made on this site have it. Whoever takes an order pays: a buyer on top of the price, a
seller out of what they get. Whoever placed the order gets exactly what they asked for. Listings.views calls this.
"""
from dataclasses import dataclass
from decimal import Decimal

from Practice.chain import EVR, to_amount, to_sats

from .models import Company, Term, TradeFee

# A smaller fee would cost the company about as much to spend later as it is worth.
LEAST = to_sats('0.005')


@dataclass(frozen=True)
class Due:
    term: Term
    address: str
    sats: int

    @property
    def evr(self):
        return to_amount(self.sats)


def company_of(pair):
    """The company whose coin a market trades for EVR, or None."""
    if pair is None or pair.quote_token != EVR:
        return None
    return Company.objects.filter(network_mode=pair.network_mode, coin=pair.base_token).exclude(status=Company.CLOSED).select_related('vault').first()


def rate(pair):
    """The part of the price that comes on top, such as 0.01."""
    company = company_of(pair)
    return Decimal(company.terms['fee']) / 100 if company else Decimal(0)


def due(pair, total):
    """What a trade for so much EVR brings the company, or None."""
    company = company_of(pair)
    term = company and company.term
    if not term:
        return None
    sats = int(to_sats(total) * Decimal(company.terms['fee']) / 100)
    return Due(term, company.vault.address, sats) if sats >= LEAST else None


def on_top(pair, total):
    """The same as an amount, 0 when there is none."""
    found = due(pair, total)
    return found.evr if found else Decimal(0)


def record(settlement, fee):
    TradeFee.objects.create(term=fee.term, settlement=settlement, sats=fee.sats)


def earned(term):
    """Satoshis of EVR from trades that went through."""
    return sum(TradeFee.objects.filter(term=term, settlement__status='settled').values_list('sats', flat=True))
