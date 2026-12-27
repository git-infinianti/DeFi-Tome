"""Plain-English descriptions of poker hands for the casino pages."""

from itertools import combinations

from .dec_service import _payout_odds_for_house_rule, _rank_value, _two_card_score
from .models import DecPokerHand


RANK_NAMES = {
    'A': 'ace', 'K': 'king', 'Q': 'queen', 'J': 'jack', '10': 'ten', '9': 'nine', '8': 'eight',
    '7': 'seven', '6': 'six', '5': 'five', '4': 'four', '3': 'three', '2': 'two',
}
SUIT_NAMES = {'C': 'clubs', 'H': 'hearts', 'S': 'spades', 'D': 'diamonds'}


def card_name(card):
    rank = RANK_NAMES.get(str(card.get('rank')), str(card.get('rank')))
    suit = SUIT_NAMES.get(str(card.get('suit')), str(card.get('suit')))
    return f'{rank} of {suit}'


def _best_pair_indexes(cards):
    """Positions of the two cards that count. The dealer is dealt three and uses two."""
    if len(cards) < 2:
        return ()
    return max(
        combinations(range(len(cards)), 2),
        key=lambda pair: _two_card_score([cards[index] for index in pair]),
    )


def _describe(cards):
    if len(cards) < 2:
        return ''
    high, low = sorted(cards, key=lambda card: _rank_value(card.get('rank')), reverse=True)
    high_name = RANK_NAMES.get(str(high.get('rank')), str(high.get('rank')))
    low_name = RANK_NAMES.get(str(low.get('rank')), str(low.get('rank')))
    if high_name == low_name:
        return f'a pair of {high_name}es' if high_name == 'six' else f'a pair of {high_name}s'
    return f'{high_name} and {low_name}'


def _side(cards):
    cards = list(cards or [])
    used = _best_pair_indexes(cards)
    counted = [cards[index] for index in used]
    return {
        'cards': [{'card': card, 'unused': index not in used} for index, card in enumerate(cards)],
        'label': _describe(counted),
        'score': _two_card_score(counted) if counted else (),
    }


def describe_dec_poker_hand(hand):
    """Everything a template needs to draw one hand and explain who won it."""
    player = _side(hand.player_cards)
    dealer = _side(hand.dealer_cards)
    settled = hand.settlement_status == DecPokerHand.SETTLEMENT_STATUS_SETTLED
    won = hand.result == DecPokerHand.RESULT_WIN
    if player['score'] and player['score'] == dealer['score']:
        reason = f"You both have {player['label']}. The dealer wins ties."
    else:
        winner, loser = (player, dealer) if won else (dealer, player)
        owner = 'Your' if won else "The dealer's"
        verb = 'beats' if winner['label'].startswith('a pair') else 'beat'
        reason = f"{owner} {winner['label'].removeprefix('a ')} {verb} {loser['label']}."
    return {
        'hand': hand,
        'player': player,
        'dealer': dealer,
        'settled': settled,
        'won': won,
        # An unfinished payment never paid out, so it must not be shown as a win.
        'result_label': ('Won' if won else 'Lost') if settled else 'Not completed',
        'result_class': ('win' if won else 'lose') if settled else 'open',
        'reason': reason,
    }


def dec_poker_win_percent(house_rule):
    wins, hands, _ = _payout_odds_for_house_rule(house_rule)
    return round(wins / hands * 100)
