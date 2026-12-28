"""The practice table: the dealer game with pretend chips and no payments."""

import secrets
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import F

from . import dec_rules
from .models import DecPokerHand, PracticeBankroll, PracticeHand


MINIMUM_BET = 20
MAXIMUM_BET = MINIMUM_BET * dec_rules.MAXIMUM_BET_MULTIPLE
PRIZE_PER_WIN = 30
REFILL_BELOW = 100
# The shuffle needs these inputs. Every practice hand has its own seed, so they can stay fixed.
CLIENT_SEED = 'practice'
NONCE = 1


class PracticeError(ValueError):
    """Something the player can fix. The message is shown to them."""


def bankroll_for(player):
    return PracticeBankroll.objects.get_or_create(player=player)[0]


def open_practice_hand(player):
    return PracticeHand.objects.filter(player=player, is_open=True).first()


def _take_chips(player, amount):
    taken = PracticeBankroll.objects.filter(player=player, chips__gte=amount).update(chips=F('chips') - amount)
    if not taken:
        raise PracticeError("You don't have enough practice chips for that.")


def deal_practice_hand(player, bet):
    try:
        bet = int(str(bet).strip())
    except ValueError as exc:
        raise PracticeError('Bet a whole number of chips.') from exc
    if not MINIMUM_BET <= bet <= MAXIMUM_BET:
        raise PracticeError(f'Bet between {MINIMUM_BET} and {MAXIMUM_BET} chips.')
    bankroll_for(player)
    seed = secrets.token_hex(32)
    cards = dec_rules.opening_cards(seed, CLIENT_SEED, NONCE)
    try:
        with transaction.atomic():
            _take_chips(player, bet)
            return PracticeHand.objects.create(
                player=player, opening_bet=bet, bet=bet, server_seed=seed, dealt_cards=cards, player_cards=cards,
            )
    except IntegrityError as exc:
        raise PracticeError('Finish your open practice hand first.') from exc


def choose_practice_hand(hand, choice, swap_index=None):
    outcome = dec_rules.play_out(hand.server_seed, CLIENT_SEED, NONCE, choice, swap_index)
    doubled = choice == dec_rules.CHOICE_DOUBLE
    with transaction.atomic():
        # Only one request can finish the hand.
        if not PracticeHand.objects.filter(pk=hand.pk, is_open=True).update(is_open=False):
            hand.refresh_from_db()
            return hand
        if doubled:
            _take_chips(hand.player, hand.opening_bet)
        hand.is_open = False
        hand.choice = choice
        hand.swapped_index = swap_index if choice == dec_rules.CHOICE_SWAP else None
        hand.bet = hand.opening_bet * (2 if doubled else 1)
        hand.player_cards = outcome['player_cards']
        hand.dealer_cards = outcome['dealer_cards']
        hand.bonus = outcome['bonus']
        hand.result = DecPokerHand.RESULT_WIN if outcome['won'] else DecPokerHand.RESULT_LOSE
        hand.prize = int(practice_prize(hand.opening_bet, bonus=outcome['bonus'], doubled=doubled)) if outcome['won'] else 0
        hand.save()
        PracticeBankroll.objects.filter(player=hand.player).update(chips=F('chips') + hand.prize)
    return hand


def practice_prize(bet, *, bonus='', doubled=False):
    return dec_rules.prize_amount(Decimal(PRIZE_PER_WIN), MINIMUM_BET, bet, 0, bonus=bonus, doubled=doubled)


def refill_practice_chips(player):
    bankroll_for(player)
    refilled = PracticeBankroll.objects.filter(player=player, chips__lt=REFILL_BELOW).update(
        chips=PracticeBankroll.STARTING_CHIPS,
    )
    if not refilled:
        raise PracticeError(f'You can refill when you have fewer than {REFILL_BELOW} chips.')
