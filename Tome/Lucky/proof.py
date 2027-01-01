"""Proof of play: chips are only paid out after the site has played every round again.

A payment out of the casino carries a file with all that happened since the last one: the chips bought and brought in,
and every round with its secret, word and moves. check_proof() works it all out again from that file alone.

What it shows: that each round came out as the secret and the word decide, that the secret was fixed before the word was
chosen, and that the chips add up. What it can't show: that the site picked its secrets by chance.
"""
import hashlib
import json
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from .bought import won_back
from .games import BY_SLUG, fingerprint
from .games.base import SLOTS, IllegalMove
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


def build_proof(seat, coin, amount_sats, to_address):
    """The proof for paying a coin out of a locked seat, whose book was just ended."""
    house = seat.house
    return {
        'proof_of_play': VERSION, 'casino': house.title, 'coin': house.coin, 'network': house.network_mode,
        'rules_hash': house.rules_hash, 'games': fingerprint(), 'to': to_address,
        'start': _of_each(seat, 'carried_sats'),
        # Every chip bet on a slot machine wins the jackpot with a chance of one in so many. 0 where there is none.
        'jackpot_odds': house.rules['jackpot_odds'] if house.till_id else 0,
        # Only chips bought with EVR take part in the jackpot: how many of the chips were at the start and are at the end.
        'bought': {'start': plain(coins(seat.carried_bought_sats)), 'end': plain(coins(seat.bought_sats))},
        'other': [
            {'kind': entry.kind, 'amount': plain(coins(entry.amount_sats)), **({'coin': entry.coin} if entry.coin else {}), **entry.data} for entry in open_entries(seat)
        ],
        'books': [
            {
                'commitment': book.commitment, 'secret': book.secret, 'word': book.word,
                # In order: game, bet, moves, staked, paid. Amounts in hundred-millionths of a coin. A slot machine that pays
                # another coin adds which, and how much of it is paid where a win is one chip.
                'rounds': [
                    [round.game, round.bet_sats, round.moves, round.staked_sats, round.paid_sats,
                     *([] if round.pays_chips else [round.paid_coin, round.rate])]
                    for round in book.rounds.select_related('machine__house', 'seat__house').order_by('number')
                ],
                # Number of the round and what it won in EVR. 0 when the jackpot was still too small to be won.
                'jackpots': [list(one) for one in book.rounds.filter(jackpot_sats__isnull=False).order_by('number').values_list('number', 'jackpot_sats')],
                # Number of a spin and how much of its bet was bought chips, each one chance at the jackpot. Spins that aren't here had none.
                'bought': [list(one) for one in book.rounds.filter(bought_sats__gt=0).order_by('number').values_list('number', 'bought_sats')],
            }
            for book in open_books(seat)
        ],
        'end': ends(seat),
        'paid_coin': coin, 'amount': plain(coins(amount_sats)),
    }


def _of_each(seat, field):
    return {row.coin: plain(coins(getattr(row, field))) for row in seat.purses.all()} | {seat.house.coin: plain(coins(getattr(seat, field)))}


def ends(seat):
    """What a player has here of each coin."""
    return _of_each(seat, 'balance_sats')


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
    books, wrong, count, net = document['books'], [], 0, defaultdict(int)
    are_jackpots_right = True
    # Proofs from before the rule that only bought chips count have no 'bought': every chip of a spin was a chance then.
    has_bought = 'bought' in document
    bought_used = bought_back = 0
    kept = [book for book in books if commitment(book['secret']) == book['commitment']]
    yield (
        'Secrets', 'Each secret is the one whose fingerprint was shown before the first bet.' if len(kept) == len(books)
        else 'A secret was changed after its fingerprint was shown.', len(kept) == len(books),
    )
    for book in books:
        hits = []
        chances = _chances_of(book) if has_bought else None
        for number, (slug, bet, moves, staked, paid, *other) in enumerate(book['rounds'], start=1):
            count += 1
            is_slot = BY_SLUG[slug].kind == SLOTS
            paid_coin, rate = other or (document['coin'], '1')
            tickets = bet if chances is None else chances.pop(number, 0)
            if chances is not None and (not is_slot and tickets or tickets > bet):
                raise ValueError('More chances than chips were bet.')
            if has_bought and is_slot:
                bought_used += tickets
                bought_back += won_back(bet, tickets, paid) if paid_coin == document['coin'] else 0
            if is_slot and document['jackpot_odds'] and hits_jackpot(book['secret'], book['word'], number, tickets, document['jackpot_odds']):
                hits.append(number)
            net[document['coin']] -= staked
            net[paid_coin] += paid
            if not is_round_right(book['secret'], book['word'], number, slug, bet, moves, staked, paid, rate):
                wrong.append(count)
        if chances:
            raise ValueError('Chances for a round that isn\'t there.')
        are_jackpots_right &= [number for number, _sats in book['jackpots']] == hits and all(sats >= 0 for _number, sats in book['jackpots'])
        net['EVR'] += sum(sats for _number, sats in book['jackpots'])
    yield (
        'Rounds', f'{count:,} round{"" if count == 1 else "s"} played again, with the same result.' if not wrong
        else f'{len(wrong)} of {count:,} rounds come out differently, first number {wrong[0]}.', not wrong,
    )
    if document['jackpot_odds']:
        yield (
            'Jackpot', 'It was won exactly in the rounds that the secrets decide.' if are_jackpots_right
            else 'The rounds that won the jackpot are not the ones that the secrets decide.', are_jackpots_right,
        )
    if document['jackpot_odds'] and has_bought:
        yield _bought_finding(document, bought_used, bought_back)
    spins = [entry for entry in document['other'] if entry['kind'] == Entry.KIND_WHEEL]
    if spins:
        by_commitment = {book['commitment']: book for book in kept}
        are_spins_right = len({entry['day'] for entry in spins}) == len(spins) and all(
            is_wheel_right(by_commitment.get(entry['commitment']), entry, document['coin']) for entry in spins)
        yield (
            'Daily wheel', 'It stopped where the secrets decide, once a day.' if are_spins_right
            else 'A prize of the daily wheel is not the one that the secrets decide.', are_spins_right,
        )
    chip, paid_coin, amount = document['coin'], document['paid_coin'], Decimal(document['amount'])
    start, end = ({coin: Decimal(value) for coin, value in document[key].items()} for key in ('start', 'end'))
    other = defaultdict(Decimal)
    for entry in document['other']:
        other[entry.get('coin', chip)] += Decimal(entry['amount'])
    for coin in sorted({chip, paid_coin, *start, *end, *net, *other}, key=lambda one: (one != chip, one)):
        begin, brought, left = start.get(coin, Decimal(0)), other[coin], end.get(coin, Decimal(0))
        out = amount if coin == paid_coin else Decimal(0)
        adds_up = begin >= 0 and begin + brought + coins(net[coin]) == left and out <= left and (coin != paid_coin or out > 0)
        came = f', {plain(brought)} bought, brought in or won outside of the rounds' if coin == chip else f', {plain(brought)} from the daily wheel and the counter' if brought else ''
        yield (
            coin, f'{plain(begin)} at the start{came} and {plain(coins(net[coin]))} from the rounds make {plain(left)}.'
                  + (f' {plain(out)} of it was paid out.' if out else '') if adds_up else 'The amounts don\'t add up.', adds_up,
        )


def _chances_of(book):
    """{number: bought chips bet} of a book, in a proof that has them."""
    chances = {}
    for number, sats in book['bought']:
        if type(number) is not int or type(sats) is not int or sats <= 0 or number in chances:
            raise ValueError('Chances that can\'t be read.')
        chances[number] = sats
    return chances


def _bought_finding(document, used, back):
    """Bought chips only ever come from buying them, or back from spins that used them. Every other way they leave."""
    start, end = (Decimal(document['bought'][key]) for key in ('start', 'end'))
    bought_in = sum((Decimal(entry['amount']) for entry in document['other'] if entry['kind'] == Entry.KIND_BUY), Decimal(0))
    chips_at_end = Decimal(document['end'].get(document['coin'], 0))
    is_right = start >= 0 and 0 <= end <= chips_at_end and coins(used) + end <= start + bought_in + coins(back)
    return (
        'Jackpot chips', f'{plain(coins(used))} chips took part in the jackpot. None came from anywhere but buying them with EVR, or winning them back with bought chips.'
        if is_right else 'More chips took part in the jackpot than were bought.', is_right,
    )


def bought_taken(document):
    """The bought chips that a payment of chips took along, in satoshis: those that were more than the chips left after it."""
    if document['paid_coin'] != document['coin']:
        return 0
    end = int(Decimal(document['bought']['end']) * SATS)
    left = int((Decimal(document['end'].get(document['coin'], 0)) - Decimal(document['amount'])) * SATS)
    return max(end - max(left, 0), 0)


def is_round_right(secret, word, number, slug, bet, moves, staked, paid, rate='1'):
    if type(bet) is not int or bet <= 0:
        return False
    try:
        result = BY_SLUG[slug].play(Draw(secret, word, number), moves)
    except (IllegalMove, KeyError):
        return False
    return result.is_done and (staked, paid) == (part(bet, result.staked), part(bet, result.paid * Fraction(rate)))


def part(bet_sats, multiple):
    """So many times the bet, in whole satoshis."""
    return bet_sats * multiple.numerator // multiple.denominator


def hits_jackpot(secret, word, number, bet_sats, odds):
    """Whether a spin wins the jackpot. It has a draw of its own, so it never says anything about the reels."""
    return Draw(secret, word, f'{number}:jackpot').ticket(bet_sats, odds * SATS)


def wheel_place(secret, word, day, weights):
    """Where a daily wheel stops, as the index of one of its places. A draw of its own, as for the jackpot."""
    return Draw(secret, word, f'daily:{day}').weighted(weights)


def is_wheel_right(book, entry, chip):
    """Whether a prize of the daily wheel is the one that its book decides. entry['wheel']: [coin, amount, weight] of every place."""
    if book is None or wheel_place(book['secret'], book['word'], entry['day'], [weight for _coin, _amount, weight in entry['wheel']]) != entry['place']:
        return False
    coin, amount, _weight = entry['wheel'][entry['place']]
    return (coin, amount) == (entry.get('coin', chip), entry['amount'])


KIND_NAMES = dict(Entry.KIND_CHOICES)
