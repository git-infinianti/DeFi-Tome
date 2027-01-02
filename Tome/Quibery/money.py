"""The money of all quib games on one page, for the money record (Chain/ledger_views.py): per coin what was made, what was
destroyed and what is in circulation, with the Quibery rate beside it.

Everything comes from the money record (Chain/ledger.py) and from the towns' own records, so it adds up the same for anybody
who downloads them:

    made            every mint line of the coin: its first issue and every time more was made
    destroyed       every burn line of the coin, sent on the network to an address nobody can spend from
    locked in towns coins that a Quib Frontier town destroyed from its fees: they lie under 'burned' in the town's pot, where
                    no rule of the game moves them (Frontier/burning.py), so they count as out of circulation too
    in circulation  made - destroyed - locked in towns
"""
from decimal import Decimal

from Tome.rpc_client import get_current_network_mode

SATS = Decimal(100_000_000)
GAMES = {'counting_house': 'Counting House','quibloom': 'Quibloom', 'frontier': 'Quib Frontier', 'lucky': 'Night district', 'exchange': 'Quib Exchange', 'quibery': 'Quibery'}


def _where(place):
    """'quibloom:3' -> ('Quibloom', the game's title)."""
    kind, _sep, number = str(place or '').partition(':')
    game = GAMES.get(kind, GAMES.get(kind.split('_')[0], kind.capitalize() or 'The site'))
    title = ''
    if number.isdigit():
        try:
            if kind == 'quibloom':
                from Quibloom.models import Garden
                title = Garden.objects.filter(pk=int(number)).values_list('title', flat=True).first() or ''
            elif kind == 'frontier':
                from Frontier.models import Land
                title = Land.objects.filter(pk=int(number)).values_list('title', flat=True).first() or ''
        except Exception:  # noqa: BLE001 - a name is only for showing
            title = ''
    return game, title


def locked_in_towns(network):
    """{coin: amount} destroyed inside towns: their 'burned' owner, by the asset of each town's coin."""
    try:
        from Frontier.burning import BURNED
    except ImportError:
        return {}
    from django.db.models import Sum

    from Frontier.models import COIN, Account, Ware
    coins = dict(Ware.objects.filter(land__network_mode=network, unit=COIN).values_list('land_id', 'asset'))
    found = {}
    rows = Account.objects.filter(land__network_mode=network, owner=BURNED, unit=COIN, sats__gt=0).values('land_id').annotate(sats=Sum('sats'))
    for row in rows:
        coin = coins.get(row['land_id'])
        if coin:
            found[coin] = found.get(coin, Decimal(0)) + Decimal(row['sats']) / SATS
    return found


def coins(network=None):
    """[{coin, games, made, destroyed, locked, circulating}] for every coin in the money record, by name."""
    try:
        from Chain import ledger
        from Chain.models import ChainAction, LedgerEntry, MainAsset
    except ImportError:
        return []
    network = network or get_current_network_mode()
    entries = ledger.counted(LedgerEntry.objects.filter(network_mode=network).exclude(coin=''))
    places = {}
    for coin, place in entries.values_list('coin', 'place').distinct():
        places.setdefault(coin, set()).add(place)
    # The site can adopt an existing root without making any coins. Its prior
    # supply is not a site mint. Show it separately; the legacy record may not
    # know a baseline, in which case do not pretend circulation is zero.
    issuer = MainAsset.objects.filter(network_mode=network).select_related('action').first()
    if issuer and (not issuer.action or issuer.action.status == ChainAction.STATUS_CONFIRMED):
        places.setdefault(issuer.root_name, set()).add('counting_house')
    else:
        issuer = None
    from Frontier.models import COIN, Land, Ware
    towns = {ware.asset: ware for ware in Ware.objects.filter(unit=COIN, land__network_mode=network).exclude(land__status=Land.STATUS_FAILED).select_related('land', 'action')}
    for coin, ware in towns.items():
        places.setdefault(coin, set()).add(f'frontier:{ware.land_id}')
    locked = locked_in_towns(network)
    rows = []
    for coin in sorted(places):
        made, destroyed = ledger.totals(coin, network)
        held = locked.get(coin, Decimal(0))
        games = sorted({' '.join(part for part in _where(place) if part) for place in places[coin]})
        shared = bool(issuer and issuer.root_name == coin)
        prior = None
        if shared and issuer.action and 'previous_supply' in issuer.action.details:
            prior = Decimal(str(issuer.action.details['previous_supply']))
        supply = made + (prior or Decimal(0))
        known = not shared or prior is not None
        # An imported town's earlier external supply is not a site mint. The
        # public town page checks total issuance and burns on the node instead.
        town = towns.get(coin)
        if town and not town.is_new and (town.action_id is not None or not made):
            known = False
        rows.append({
            'town_id': town.land_id if town else None,
            'coin': coin, 'games': games, 'made': made, 'destroyed': destroyed, 'locked': held,
            'shared': shared, 'prior_supply': prior,
            'circulating': max(Decimal(0), supply - destroyed - held) if known else None,
            'destroyed_percent': (destroyed + held) * 100 / supply if known and supply else None,
        })
    return rows


def summary(network=None):
    """What the money page shows beside the record: the Quibery rate and the coins."""
    from . import bank
    network = network or get_current_network_mode()
    latest = bank.latest(network)
    return {
        'rate': bank.reference_rate(network=network), 'latest': latest, 'default_rate': bank.DEFAULT,
        'following': len(bank.followers(network)), 'coins': coins(network),
    }
