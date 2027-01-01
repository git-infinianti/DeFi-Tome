"""The arcade games of other copies of DeFi Tome, so that every copy sees what there is to play.

Each copy lists its open games in one note on the relays (DeFi/shared_swaps.py), also a copy on somebody's own computer without
a public address. The game runs on the copy that opened it. People elsewhere go to its address, or play over the relays when it
has none (Lucky/over.py). They play with the wallet that they have here: see Lucky/game_elsewhere.py, and Lucky/guest_wallet.py for the other side.
Casinos have more to say and take guests: see Lucky/elsewhere.py.

Towns of Quib Frontier and companies of Quib Exchange have notes of their own, each with its own topic: copies from before them
would drop a whole list that has a kind of game in it which they don't know.
"""
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta

from django.core.cache import cache
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from DeFi import shared_swaps
from DeFi.shared_swaps import NodeAway
from Exchange.models import Company
from Frontier.models import COIN, GOODS, Land
from Lightning import nostr, relays
from Lucky import letters
from Lucky.models import House, SharedCasino
from Poker.models import PokerTable
from Quibloom.models import Garden
from Settings.networks import site_network
from Tome.rpc_client import get_current_network_mode, using_network_mode

from .models import SharedGame

VERSION = 1
TOPIC, TOWN_TOPIC, COMPANY_TOPIC = 'defi-tome-game', 'defi-tome-town', 'defi-tome-company'
# What a note with one of these topics is about. The first topic has all other kinds.
OWN_TOPICS = {TOWN_TOPIC: SharedGame.FRONTIER, COMPANY_TOPIC: SharedGame.EXCHANGE}
TOPICS = (TOPIC, *OWN_TOPICS)
NOTE_FIELDS = {'v', 'network', 'url', 'games'}
# A tag and not a field, because older copies drop notes with fields that they don't know.
TAKES_GUESTS = ['guests', '1']
# The same from a copy without an address: they come over the relays (Lucky/over.py). Older copies only look for the one above.
GUESTS_OVER = ['guests', 'nostr']
MAX_GAMES, MAX_NOTE, MAX_SITES, SHOWN = 30, 12_000, 200, 30


# ---------- What this copy tells the others ----------

def _own_games(network):
    """(kind, number, title, coin, name of the coin) of each open game."""
    gardens = Garden.objects.filter(network_mode=network, status=Garden.STATUS_OPEN)
    games = [(SharedGame.QUIBLOOM, one.pk, one.title, one.coin, one.coin_name) for one in gardens[:MAX_GAMES]]
    if not (letters.own_url() and shared_swaps.can_send(network)):  # older copies only know casinos with an address from Lucky/elsewhere.py
        houses = House.objects.filter(network_mode=network, status=House.STATUS_OPEN)
        games += [(SharedGame.CASINO, one.pk, one.title, one.coin, one.coin_name) for one in houses[:MAX_GAMES]]
    # Only tables in a casino take new players from elsewhere.
    tables = PokerTable.objects.filter(
        network_mode=network, status=PokerTable.STATUS_WAITING, house__isnull=False,
    ).select_related('house')
    for one in tables[:MAX_GAMES]:
        games.append((SharedGame.HOLDEM, one.pk, one.name, one.house.coin, one.house.coin_name))
    return [game for game in map(list, games) if _is_game(game)][:MAX_GAMES]


def _own_towns(network):
    lands = Land.objects.filter(network_mode=network, status=Land.STATUS_OPEN).prefetch_related('ware_set')[:MAX_GAMES]
    games = [[SharedGame.FRONTIER, one.pk, one.title, one.wares[COIN].asset, one.wares[COIN].name] for one in lands]
    return [game for game in games if _is_game(game)]


def _town_specialties(network):
    """A tag for each open town that is rich in a good or short of one (Frontier/specialty.py):
    ['specialty', number, good, its name, percent, good, its name, percent], with '' where there is none. Older copies ignore it."""
    from Frontier import specialty
    found = []
    for one in Land.objects.filter(network_mode=network, status=Land.STATUS_OPEN).prefetch_related('ware_set')[:MAX_GAMES]:
        shown = specialty.of(one.rules)
        if shown:
            found.append(['specialty', str(one.pk), *(
                part for side in ('rich', 'poor') for part in (
                    (shown[side], one.wares[shown[side]].name, str(shown[f'{side}_percent'])) if shown[side] else ('', '', ''))
            )])
    return found


def _read_specialty(tag):
    """(number, {rich, rich_name, rich_percent, poor, poor_name, poor_percent}) from such a tag, or None when its form is wrong."""
    if len(tag) != 8 or not tag[1].isdecimal() or len(tag[1]) > 10:
        return None
    found = {}
    for side, (good, name, percent) in (('rich', tag[2:5]), ('poor', tag[5:8])):
        if (good, name, percent) == ('', '', ''):
            found.update({side: '', f'{side}_name': '', f'{side}_percent': 0})
        elif good in GOODS and _is_text(name, 32) and percent.isdecimal() and 0 < int(percent) <= 100:
            found.update({side: good, f'{side}_name': name, f'{side}_percent': int(percent)})
        else:
            return None
    return (int(tag[1]), found) if (found['rich'] or found['poor']) and found['rich'] != found['poor'] else None


def specialty_key(site, network, number):
    return f'shared-town-specialty-{network}-{site}-{number}'


def specialty_of(game):
    """What the copy of a town elsewhere said about what it is rich in and short of, or None."""
    return cache.get(specialty_key(game.site, game.network_mode, game.number)) if game.kind == SharedGame.FRONTIER else None


def _own_companies(network):
    companies = Company.objects.filter(network_mode=network, status=Company.OPEN)[:MAX_GAMES]
    return [game for game in ([SharedGame.EXCHANGE, one.pk, one.title, one.coin, one.coin] for one in companies) if _is_game(game)]


def own_events():
    """The notes about the games, towns and companies of this site that are due, and what to call with the ids that arrived."""
    network = site_network()
    notes = [
        _own_note(network, TOPIC, 'games', _own_games(network)),
        _own_note(network, TOWN_TOPIC, 'towns', _own_towns(network), _town_specialties(network)),
        _own_note(network, COMPANY_TOPIC, 'companies', _own_companies(network)),
    ]

    def arrived(accepted):
        for _events, tell in notes:
            tell(accepted)
    return [event for events, _tell in notes for event in events], arrived


def _own_note(network, topic, name, games, more_tags=()):
    """([the note] when it is due, what to call with the ids that arrived)."""
    told_key, shown_key = f'shared-{name}-told-{network}', f'shared-{name}-shown-{network}'
    content = {'v': VERSION, 'network': network, 'url': letters.own_url(), 'games': games}
    text, shown = json.dumps(content, separators=(',', ':')), cache.get(shown_key)
    # Where nothing can be sent, nobody could play.
    tags = [TAKES_GUESTS if letters.own_url() else GUESTS_OVER] if shared_swaps.can_send(network) else []
    tags += list(more_tags)
    now_is = hashlib.sha256(f'{text} {tags}'.encode()).hexdigest()
    # Without games there is only something to say while the relays still have the last ones.
    if cache.get(told_key) == now_is or not (content['games'] or shown):
        return [], lambda accepted: None
    event = nostr.make_event(
        shared_swaps.site_key(), shared_swaps.KIND_SWAP, text,
        [['d', f'defi-tome/{name}/{network}'], ['t', topic], ['client', 'defi-tome'], *tags],
        # Of two notes from the same second, a relay may keep the older one.
        created_at=max(time.time(), (shown or 0) + 2),
    )

    def arrived(accepted):
        if event['id'] in accepted:
            cache.set(told_key, now_is, shared_swaps.PUBLISH_AGAIN.total_seconds())
            cache.set(
                shown_key, event['created_at'] if content['games'] else None, shared_swaps.OFFER_LIFETIME.total_seconds(),
            )
    return [event], arrived


# ---------- What the others tell this copy ----------

def _is_text(text, longest):
    return isinstance(text, str) and 1 <= len(text) <= longest and text.isprintable()


def _is_game(game):
    if not isinstance(game, list) or len(game) != 5:
        return False
    kind, number, title, coin, coin_name = game
    if kind not in list(SharedGame.KINDS) or type(number) is not int or not 0 < number < 2 ** 31 or not _is_text(title, 60):
        return False
    if (coin, coin_name) == ('', ''):
        return kind == SharedGame.HOLDEM  # a free table, which only older copies still have
    return _is_text(coin, 32) and shared_swaps._is_name(coin) and _is_text(coin_name, 32)


def parse_note(text):
    """The content of a note, or None when its form is wrong."""
    try:
        note = json.loads(text) if len(text) <= MAX_NOTE else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(note, dict) or set(note) != NOTE_FIELDS or note['v'] != VERSION or note['network'] not in shared_swaps.NETWORKS:
        return None
    if note['url'] != '' and (not isinstance(note['url'], str) or letters.clean_url(note['url']) != note['url']):
        return None
    games = note['games']
    if not isinstance(games, list) or len(games) > MAX_GAMES or not all(map(_is_game, games)):
        return None
    return note if len({(game[0], game[1]) for game in games}) == len(games) else None


def _kinds_of(event):
    """The kinds of game that a note can be about, by its topic."""
    for topic, kind in OWN_TOPICS.items():
        if ['t', topic] in event['tags']:
            return [kind]
    return [kind for kind in SharedGame.KINDS if kind not in OWN_TOPICS.values()]


def _coin_exists(coin, network):
    key = f'shared-games-coin-{network}-{coin}'
    known = cache.get(key)
    if known is None:
        found = shared_swaps._ask('getassetdata', coin)
        known = isinstance(found, dict) and found.get('name') == coin
        cache.set(key, known, 3600 if known else 60)
    return known


def remember(events):
    """Keep the newest list of games, of towns and of companies of each other copy. The coins have to exist, and the rest is what that copy says."""
    now, network, seen = time.time(), site_network(), set()
    for event in events:  # newest first
        site = event['pubkey']
        if site == shared_swaps._site() or event['created_at'] > now + 600:
            continue
        note, kinds = parse_note(event['content']), _kinds_of(event)
        if note is None or note['network'] != network or (site, kinds[0]) in seen or any(game[0] not in kinds for game in note['games']):
            continue
        seen.add((site, kinds[0]))
        at = datetime.fromtimestamp(event['created_at'], tz=UTC)
        mine = SharedGame.objects.filter(site=site, network_mode=network, kind__in=kinds)
        if mine.filter(seen_at__gte=at).exists() or shared_swaps._is_resting(network):
            continue
        if not SharedGame.objects.filter(site=site).exists() and SharedGame.objects.values('site').distinct().count() >= MAX_SITES:
            continue
        with using_network_mode(network):
            try:
                games = [game for game in note['games'] if not game[3] or _coin_exists(game[3], network)]
            except NodeAway as exc:
                shared_swaps._rest(network, exc)
                continue
        if kinds == [SharedGame.FRONTIER]:
            # Not a field of SharedGame, so that no table changes: it lives as long as the list is shown, and comes again with each note.
            said = dict(filter(None, (_read_specialty(tag) for tag in event['tags'] if tag[:1] == ['specialty'])))
            for game in games:
                cache.set(specialty_key(site, network, game[1]), said.get(game[1]), shared_swaps.OFFER_LIFETIME.total_seconds())
        with transaction.atomic():
            mine.delete()
            SharedGame.objects.bulk_create([
                SharedGame(
                    site=site, network_mode=network, url=note['url'] or (letters.NOSTR + site if GUESTS_OVER in event['tags'] else ''), seen_at=at,
                    kind=kind, number=number, title=title, coin=coin, coin_name=coin_name,
                    takes_guests=kind not in (SharedGame.CASINO, SharedGame.EXCHANGE) and (TAKES_GUESTS if note['url'] else GUESTS_OVER) in event['tags'],
                ) for kind, number, title, coin, coin_name in games
            ])
    SharedGame.objects.filter(seen_at__lt=timezone.now() - timedelta(days=1)).delete()


def open_elsewhere():
    """Games of other copies on the network in use that were told about a short while ago. Free tables are left out."""
    if not relays.is_configured():
        return SharedGame.objects.none()
    since = timezone.now() - shared_swaps.OFFER_LIFETIME
    casinos = SharedCasino.objects.filter(site=OuterRef('site'), network_mode=OuterRef('network_mode'), number=OuterRef('number'), seen_at__gte=since)
    return SharedGame.objects.filter(network_mode=get_current_network_mode(), seen_at__gte=since).exclude(coin='').exclude(
        Q(kind=SharedGame.CASINO) & Exists(casinos),  # it says more about itself in Lucky/elsewhere.py
    )
