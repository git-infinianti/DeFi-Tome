"""Town-local issuance policy and transparent reserves; no automated issuance."""
from decimal import Decimal, InvalidOperation

from django.core.cache import cache
from django.db.models import Q, Sum
from django.utils import timezone

from Chain import ledger
from Chain.chain import AtomicTransaction, ChainError, call, coin_data, parse_amount, to_amount, to_sats, user_party
from Chain.actions import perform
from Chain.models import ChainAction, LedgerEntry
from Media.asset_metadata import build_asset_metadata, fetch_metadata_json, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Quibloom.proof import plain
from Tome.rpc_client import get_current_network_mode
from Wallet.rpc import _resolve_burn_address
from .models import Account, COIN, Land, Shipment, Ware
from .network import on_its_network
from .options import COIN as COIN_AMOUNT, YES_NO, Option

MAX_SUPPLY = Decimal(21_000_000_000)
OPTIONS = (
    Option('mint_enabled', 'Monetary policy', 'Allow authorized new issuance into the town chest', YES_NO, True,
           help='No automatic issuance. Turning this off disables minting through this site, not the blockchain owner token.'),
    Option('mint_cap', 'Monetary policy', 'Maximum total issued currency supply', COIN_AMOUNT, MAX_SUPPLY, 1, MAX_SUPPLY,
           help='The app checks total on-chain supply before making more. Lowering the cap does not burn existing currency. '
                'An external administrator token holder can still reissue outside the site.'),
)


def town_for(coin, network=None):
    """The town whose currency this is, even while paused or being opened."""
    found = Ware.objects.filter(unit=COIN, asset=coin, land__network_mode=network or get_current_network_mode()).exclude(
        land__status=Land.STATUS_FAILED).select_related('land').first()
    return found.land if found else None


def _pending(coin):
    return ChainAction.objects.here().filter(kind__in=('frontier_mint', 'exchange_more', 'quibloom_reissue'),
                                             status__in=ChainAction.OPEN_STATUSES, details__coin=coin)


def check_issuance(land, supply, amount):
    if not land.rules['mint_enabled']:
        raise ChainError('New issuance is disabled by this town’s monetary policy.')
    ceiling = min(MAX_SUPPLY, Decimal(land.rules['mint_cap']))
    if supply + amount > ceiling:
        raise ChainError(f'This town’s issuance ceiling is {plain(ceiling)}. Current issued supply is {plain(supply)}.')


def _chain_values(land):
    coin = land.wares[COIN].asset
    key = f'frontier-money:{land.network_mode}:{coin}'
    cached = cache.get(key)
    if cached is not None:
        return cached
    supply, burned = None, None
    try:
        data = coin_data(coin)
        supply = Decimal(str(data['amount']))
        if not supply.is_finite() or supply < 0:
            supply = None
        found = call('listassetbalancesbyaddress', _resolve_burn_address('global_burn_address'))
        if isinstance(found, dict):
            amount = Decimal(str(found.get(coin, 0)))
            if amount.is_finite() and amount >= 0:
                burned = amount
    except (ChainError, KeyError, TypeError, ValueError, InvalidOperation):
        pass
    result = {'supply': supply, 'chain_burned': burned, 'checked_at': timezone.now()}
    cache.set(key, result, 60)
    return result


@on_its_network
def summary(land):
    """Local monetary policy and balances, no mutation; incomplete network data stays unknown."""
    from . import granary, burning, taxes, treasury_reserve
    coin = land.wares[COIN].asset
    data = _chain_values(land)
    held = dict(Account.objects.filter(land=land, unit=COIN, owner__in=('chest', 'treasury')).values_list('owner', 'sats'))
    burns = burning.summary(land)
    retired = burns['retired']
    entries = LedgerEntry.objects.filter(network_mode=land.network_mode, coin=coin, kind=ledger.MINT).filter(
        Q(action=None) | Q(action__status=ChainAction.STATUS_CONFIRMED))
    minted = entries.aggregate(total=Sum('amount'))['total'] or Decimal(0)
    recent = [ledger.as_data(entry) for entry in entries.select_related('action').order_by('-number')[:5]]
    circulating = None
    if data['supply'] is not None and data['chain_burned'] is not None and not burns['pending']:
        circulating = max(Decimal(0), data['supply'] - data['chain_burned'] - retired)
    rate = granary.policy_rate(land)
    budget = taxes.current(land)
    return {**data, 'circulating': circulating, 'retired': retired, 'pending_burn': burns['pending'],
            'settled_burn': burns['confirmed'], 'recorded_mints': minted,
            'recent_mints': recent, 'reserve': treasury_reserve.shown(land), 'chest': to_amount(held.get('chest', 0)), 'treasury': to_amount(held.get('treasury', 0)),
            'mint_cap': land.rules['mint_cap'], 'mint_enabled': land.rules['mint_enabled'],
            'rate': rate, 'local': not land.rules['follows_reference'],
            'rates': granary.rates_of(land.rules, granary.followed_rate(land)),
            'wage_percent': land.rules['wage_percent'], 'budget_days': land.rules['budget_days'],
            'sales_tax': Decimal(budget.sales_tax) / 100 if budget else Decimal(0),
            'income_tax': Decimal(budget.income_tax) / 100 if budget else Decimal(0)}


def _metadata(land, data, supply, amount):
    coin = land.wares[COIN].asset
    try:
        existing = fetch_metadata_json(data['ipfs_hash']) if data.get('ipfs_hash') else build_asset_metadata(
            coin, {'name': land.wares[COIN].name, 'type': 'Tokens', 'description': f'Local currency of {land.title}'})
        if not isinstance(existing, dict):
            raise ValueError('Not a metadata object')
        practice = existing.get('practice', {})
        if not isinstance(practice, dict):
            raise ValueError('Invalid town metadata')
        practice = {'first_supply': practice.get('first_supply', practice.get('supply', plain(supply - amount))),
                    **practice, 'supply': plain(supply), 'money': ledger.policy_terms(coin, making=amount),
                    'options': land.options, 'rules_hash': land.rules_hash}
        return store_asset_metadata({**existing, 'practice': practice})
    except (KeyError, ValueError, StorageUnavailable) as exc:
        raise ChainError('The currency metadata could not be updated on IPFS. Nothing was sent.') from exc


@on_its_network
def mint(land, user, typed_amount, typed_coin, reason):
    """Explicit, policy-checked reissue into this town pot. Existing control custody stays unchanged."""
    from Exchange import companies, founding
    from Quibloom.coin import _check_can_pay
    from .open import require_ready
    from .wharf import same_pot
    land = require_ready(land)
    coin = land.wares[COIN].asset
    if str(typed_coin or '').strip().upper() != coin:
        raise ChainError(f'Type {coin} to confirm irreversible issuance.')
    reason = ' '.join(str(reason or '').split())[:200]
    if not reason:
        raise ChainError('Say why new currency is needed. The reason is public in the money record.')
    if not companies.may_found(user, coin):
        raise ChainError(f'The administrator token {coin}! is not controlled by this wallet or the authorized site.')
    data = coin_data(coin)
    if not int(data.get('reissuable') or 0):
        raise ChainError('The currency is not reissuable on-chain.')
    supply = Decimal(str(data['amount']))
    amount = parse_amount(typed_amount, coin)
    check_issuance(land, supply, amount)
    if _pending(coin).exists():
        raise ChainError('Another currency issuance is waiting for confirmation.')
    payer = user_party(user)
    _check_can_pay(payer)
    owner = founding._owner(payer, coin)
    cid = _metadata(land, data, supply + amount, amount)
    statement = ledger.prepare(ledger.MINT, coin=coin, amount=amount, place=f'frontier:{land.pk}', by=ledger.ADMIN,
                               reason=reason, what=f'Made {plain(amount)} {coin} for the chest of {land.title}', required=True,
                               facts={'supply_after': plain(supply + amount), 'metadata': cid, 'rules_hash': land.rules_hash})
    build = AtomicTransaction(payer)
    build.reissue_asset(coin, land.pot.address, amount, owner=owner, metadata_cid=cid, reissuable=True)

    def record(action):
        same_pot(land)
        current = Land.objects.get(pk=land.pk)
        if current.rules_hash != land.rules_hash or current.status not in (Land.STATUS_OPEN, Land.STATUS_PAUSED):
            raise ChainError('The town rules changed. Review the issuance again.')
        if _pending(coin).exclude(pk=action.pk).exists():
            raise ChainError('Another currency issuance is waiting for confirmation.')
        # Confirm the issued supply and metadata did not change since quoting.
        latest = coin_data(coin)
        if Decimal(str(latest['amount'])) != supply or latest.get('ipfs_hash') != data.get('ipfs_hash') or not int(latest.get('reissuable') or 0):
            raise ChainError('The currency changed. Review the issuance again.')
        check_issuance(current, supply, amount)
        Shipment.objects.create(land=land, kind=Shipment.SUPPLY, unit=COIN, sats=to_sats(amount), action=action)
        statement.write(action)

    return perform(user, 'frontier_mint', f'Made {plain(amount)} {coin} for {land.title}', build, record=record,
                   details={'coin': coin, 'land': land.pk, 'amount': plain(amount), 'metadata': cid, 'reason': reason})
