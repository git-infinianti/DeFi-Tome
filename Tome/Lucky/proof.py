"""Proof of play: chips are only paid out after the site has played every round again.

A payment out of the casino carries a file with all that happened since the last one: the chips bought and brought in,
and every round with its secret, word and moves. check_proof() works it all out again from that file alone.

What it shows: that each round came out as the secret and the word decide, that the secret was fixed before the word was
chosen, and that the chips add up. What it can't show: that the site picked its secrets by chance.
"""
import hashlib
import json
from decimal import Decimal

from .games import BY_SLUG, fingerprint
from .games.base import IllegalMove
from .games.fair import Draw, commitment
from .models import Entry

VERSION = 1
SATS = 100_000_000


def plain(amount):
    """An amount as text, without zeros at the end."""
    return f'{Decimal(amount).normalize():f}'


def coins(sats):
    return Decimal(sats) / SATS


def rules_hash(options_json, coin):
    """What decides results and limits, as one fingerprint."""
    text = json.dumps(
        {'version': VERSION, 'coin': coin, 'options': options_json, 'games': fingerprint()}, sort_keys=True, separators=(',', ':'),
    )
    return hashlib.sha256(text.encode()).hexdigest()


def build_proof(seat, amount_sats, to_address, *, evr=None):
    """The proof for paying chips out of a locked seat, whose book was just ended. evr: what is paid instead of the chips."""
    house = seat.house
    return {
        'proof_of_play': VERSION, 'casino': house.title, 'coin': house.coin, 'network': house.network_mode,
        'rules_hash': house.rules_hash, 'games': fingerprint(), 'to': to_address,
        'start': plain(coins(seat.carried_sats)),
        'other': [
            {'kind': entry.kind, 'amount': plain(coins(entry.amount_sats)), **entry.data} for entry in open_entries(seat)
        ],
        'books': [
            {
                'commitment': book.commitment, 'secret': book.secret, 'word': book.word,
                # In order: game, bet, moves, staked, paid. Amounts in hundred-millionths of a coin.
                'rounds': [
                    [round.game, round.bet_sats, round.moves, round.staked_sats, round.paid_sats]
                    for round in book.rounds.order_by('number')
                ],
            }
            for book in open_books(seat)
        ],
        'end': plain(coins(seat.balance_sats)), 'amount': plain(coins(amount_sats)),
        **({'paid_in_evr': plain(evr)} if evr is not None else {}),
    }


def open_entries(seat):
    return seat.entries.filter(transfer=None, is_closed=False)


def open_books(seat):
    return seat.books.filter(transfer=None, is_closed=False, revealed_at__isnull=False)


def check_proof(document):
    """Work everything out again. Returns whether all of it is right, and [(what, details, whether it is right)]."""
    try:
        findings = list(_findings(document))
    except (KeyError, TypeError, ValueError, ArithmeticError, IndexError):
        findings = [('Format', 'This is not a proof of play that can be read.', False)]
    return all(ok for _label, _detail, ok in findings), findings


def _findings(document):
    if document['proof_of_play'] != VERSION or document['games'] != fingerprint():
        yield 'Version', 'The rules of the games have changed since, so this version of the site can\'t play them again.', False
        return
    books, wrong, count, net = document['books'], [], 0, 0
    kept = [book for book in books if commitment(book['secret']) == book['commitment']]
    yield (
        'Secrets', 'Each secret is the one whose fingerprint was shown before the first bet.' if len(kept) == len(books)
        else 'A secret was changed after its fingerprint was shown.', len(kept) == len(books),
    )
    for book in books:
        for number, (slug, bet, moves, staked, paid) in enumerate(book['rounds'], start=1):
            count += 1
            net += paid - staked
            if not is_round_right(book['secret'], book['word'], number, slug, bet, moves, staked, paid):
                wrong.append(count)
    yield (
        'Rounds', f'{count:,} round{"" if count == 1 else "s"} played again, with the same result.' if not wrong
        else f'{len(wrong)} of {count:,} rounds come out differently, first number {wrong[0]}.', not wrong,
    )
    start, end, amount = (Decimal(document[key]) for key in ('start', 'end', 'amount'))
    other = sum((Decimal(entry['amount']) for entry in document['other']), Decimal(0))
    adds_up = start + other + coins(net) == end and 0 < amount <= end and start >= 0
    yield (
        'Chips', f'{plain(start)} at the start, {plain(other)} bought, brought in or won from other players, and {plain(coins(net))} from the '
                 f'rounds make {plain(end)}. {plain(amount)} of it was paid out.' if adds_up else 'The amounts don\'t add up.', adds_up,
    )


def is_round_right(secret, word, number, slug, bet, moves, staked, paid):
    if type(bet) is not int or bet <= 0:
        return False
    try:
        result = BY_SLUG[slug].play(Draw(secret, word, number), moves)
    except (IllegalMove, KeyError):
        return False
    return result.is_done and (staked, paid) == tuple(
        bet * multiple.numerator // multiple.denominator for multiple in (result.staked, result.paid)
    )


KIND_NAMES = dict(Entry.KIND_CHOICES)
