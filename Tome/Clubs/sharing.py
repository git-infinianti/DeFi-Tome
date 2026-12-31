"""Clubs of other copies of the site, and what those copies can ask about the clubs here.

Clubs are listed in the same notes as pools (Practice/elsewhere.py), and joining or leaving one takes the same way: the copy
with the club makes the transaction, and the person's own copy checks and signs it. Asking to join is a quick question
(DeFi/calls.py), because no coins move.
"""
from decimal import Decimal

from DeFi import calls
from Practice import elsewhere
from Practice.chain import EVR, Party, PracticeError, to_amount, to_sats
from Practice.elsewhere import doer
from Practice.models import ChainAction, SharedItem
from Tome.rpc_client import get_current_network_mode
from Wallet.models import WalletAddress

from .models import Club

SERVICE = 'clubs'
MAX_BADGE_ADDRESSES = 2


# ---------- What this copy tells ----------

def own_clubs():
    """The clubs here that exist on the network and that people can join."""
    clubs = Club.objects.here().exclude(joining=Club.CLOSED).select_related('vault', 'action')
    return [club for club in clubs if club.vault.wif and (club.action is None or club.action.status == ChainAction.STATUS_CONFIRMED)]


# ---------- Clubs elsewhere ----------

def club_of(item):
    data = item.data
    club = Club(
        network_mode=item.network_mode, badge=data['badge'], title=data['title'], about=data['about'],
        joining=data['joining'], price=Decimal(data['price']),
        vault=WalletAddress(address=data['vault'], network_mode=item.network_mode),
    )
    club.elsewhere = item
    return club


def clubs_elsewhere():
    """One for each badge. Two copies with the same badge have the same owner."""
    here = set(Club.objects.here().values_list('badge', flat=True))
    found = {item.data['badge']: club_of(item) for item in elsewhere.items(SharedItem.CLUB)}
    return sorted((club for badge, club in found.items() if badge not in here), key=lambda club: club.title.lower())


def find_club(ref):
    """A club here by its number, or one elsewhere by its x-number."""
    missing = 'This club is not here any more.'
    if elsewhere.is_ref(ref):
        return club_of(elsewhere.find(SharedItem.CLUB, ref, missing))
    club = Club.objects.here().select_related('vault', 'action', 'owner').filter(pk=int(ref)).first() if str(ref).isdecimal() else None
    if club is None:
        raise PracticeError(missing)
    return club


def _change_there(user, club, addresses, *, remove, cost):
    """Ask the copy with the club for a transaction that changes this person's badge."""
    with_ = {'price': club.price, **{f'address{number}': address for number, address in enumerate(addresses)}}
    return elsewhere.ask(
        user, club.elsewhere, 'club_leave' if remove else 'club_join', with_,
        summary=f'{"Leave" if remove else "Join"} {club.title}', gives={EVR: cost} if cost else {}, gets={},
        details={'tag': {'badge': club.badge, 'addresses': addresses, 'remove': remove}},
    )


def join_there(user, club, addresses):
    from .services import join_cost, without
    addresses = without(club.badge, addresses)
    if not addresses:
        raise PracticeError('You are in this club already.')
    return _change_there(user, club, addresses, remove=False, cost=join_cost(club, addresses))


def leave_there(user, club, addresses):
    from .services import without
    missing = without(club.badge, addresses)
    addresses = [address for address in addresses if address not in missing]
    if not addresses:
        raise PracticeError('You don\'t have the badge of this club.')
    # One at a time, because the address itself has to pay: that is how the other copy knows whose it is.
    return _change_there(user, club, addresses[:1], remove=True, cost=Decimal(0))


def ask_there(club, addresses, note):
    item = club.elsewhere
    try:
        calls.ask(item.site, SERVICE, {
            'do': 'ask_to_join', 'club': item.key, 'network': item.network_mode, 'addresses': addresses, 'note': note,
        })
    except calls.CallError as exc:
        raise PracticeError(str(exc)) from exc


# ---------- Answering other copies ----------

def _posted_addresses(addresses):
    from .services import read_address
    if not isinstance(addresses, list) or not 1 <= len(addresses) <= MAX_BADGE_ADDRESSES:
        raise PracticeError('That request could not be read. The other site may have another version.')
    return list(dict.fromkeys(map(read_address, addresses)))


def _named(values):
    return _posted_addresses([value for name, value in sorted(values.items()) if name.startswith('address')])


def _own_club(key):
    if elsewhere.is_ref(key):
        raise PracticeError('This club is not here any more.')
    return find_club(key)


@doer('club_join')
def _club_join(user, key, values):
    from .services import join
    price = values.get('price', '')
    if not elsewhere._is_number(price):
        raise PracticeError('The price has changed. Look again and retry.')
    return join(user, _own_club(key), _named(values), to_amount(to_sats(price)))


@doer('club_leave')
def _club_leave(user, key, values):
    """Only the address that has the badge can pay for this, so nobody can take a badge from someone else."""
    from .services import leave
    addresses = _named(values)
    member = Party(keys={addresses[0]: None}, change=addresses[0])
    return leave(user, _own_club(key), addresses[:1], member)


@calls.answers(SERVICE)
def answer(site, body):
    from .services import ask_to_join
    note = body.get('note', '')
    if body.get('do') != 'ask_to_join' or body.get('network') != get_current_network_mode() or not isinstance(note, str):
        raise calls.Refused('The other site is on another network or has another version.')
    try:
        ask_to_join(_own_club(body.get('club')), _posted_addresses(body.get('addresses')), clean_note(note), site=site)
    except PracticeError as exc:
        raise calls.Refused(str(exc)) from exc
    return {}


def clean_note(text):
    return ''.join(char for char in str(text) if char.isprintable())[:200].strip()
