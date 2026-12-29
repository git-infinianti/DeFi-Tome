"""Plain-English descriptions of poker hands for the casino pages."""

from itertools import combinations

from django.db.models import Q

from . import dec_rules
from .dec_rules import rank_value, two_card_score
from .models import DecPokerHand


RANK_NAMES = {
    'A': 'ace', 'K': 'king', 'Q': 'queen', 'J': 'jack', '10': 'ten', '9': 'nine', '8': 'eight',
    '7': 'seven', '6': 'six', '5': 'five', '4': 'four', '3': 'three', '2': 'two',
}
SUIT_NAMES = {'C': 'clubs', 'H': 'hearts', 'S': 'spades', 'D': 'diamonds'}
BONUS_NAMES = {
    dec_rules.BONUS_HIGH_PAIR: 'High pair',
    dec_rules.BONUS_IN_A_ROW: 'Two in a row',
    dec_rules.BONUS_SUITED: 'Same suit',
}
BONUS_RULES = {
    dec_rules.BONUS_HIGH_PAIR: 'A pair of jacks, queens, kings or aces',
    dec_rules.BONUS_IN_A_ROW: 'Neighbours such as 7 and 8. An ace goes next to a king or a two',
    dec_rules.BONUS_SUITED: 'Two cards of the same suit',
}
# A short guide to the published best play. A test lists the few hands where it differs.
BEST_PLAY_TIP = (
    'Double with any pair, with an ace or king that makes a bonus, or with a queen and jack. '
    'With almost anything else, swap your lower card. '
    'Over many hands, this wins the most for every coin you bet.'
)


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
        key=lambda pair: two_card_score([cards[index] for index in pair]),
    )


def _describe(cards):
    if len(cards) < 2:
        return ''
    high, low = sorted(cards, key=lambda card: rank_value(card.get('rank')), reverse=True)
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
        'score': two_card_score(counted) if counted else (),
    }


def _outcome_reason(player, dealer, won):
    if player['score'] and player['score'] == dealer['score']:
        return f"You both have {player['label']}. The dealer wins ties."
    winner, loser = (player, dealer) if won else (dealer, player)
    owner = 'Your' if won else "The dealer's"
    verb = 'beats' if winner['label'].startswith('a pair') else 'beat'
    return f"{owner} {winner['label'].removeprefix('a ')} {verb} {loser['label']}."


def bonus_label(bonus):
    if not bonus:
        return ''
    return f'{BONUS_NAMES[bonus]}: prize × {format_multiple(dec_rules.BONUS_MULTIPLIERS[bonus])}'


def format_multiple(multiple):
    return f'{float(multiple):g}'


def bonus_rows():
    return [
        {'name': BONUS_NAMES[bonus], 'rule': BONUS_RULES[bonus], 'multiple': format_multiple(multiple)}
        for bonus, multiple in dec_rules.BONUSES
    ]


def _choice_label(hand):
    if hand.choice == dec_rules.CHOICE_DOUBLE:
        return 'Doubled'
    if hand.choice == dec_rules.CHOICE_SWAP:
        old, new = hand.dealt_cards[hand.swapped_index], hand.player_cards[hand.swapped_index]
        return f'Swapped the {card_name(old)} for the {card_name(new)}'
    if hand.choice == dec_rules.CHOICE_STAND:
        return 'Time ran out, so the hand stood' if getattr(hand, 'chosen_automatically', False) else 'Stood'
    return ''


# Saved as settlement_error while a prize waits for the winner to cover its network fee.
PRIZE_NEEDS_EVR = 'The winner has too little EVR to pay the network fee for the prize.'


def finished_hands():
    """Hands whose cards may be shown to anyone."""
    return DecPokerHand.objects.exclude(server_seed_revealed='')


def table_result_hands():
    """Finished hands worth showing on the felt, leaving out bets that were never paid."""
    return finished_hands().filter(
        Q(settlement_status__in=(
            DecPokerHand.SETTLEMENT_STATUS_SETTLED, DecPokerHand.SETTLEMENT_STATUS_SETTLING,
        ))
        | Q(settlement_status=DecPokerHand.SETTLEMENT_STATUS_RECONCILIATION_REQUIRED, opening_wager_evr__gt=0)
    )


def describe_dec_poker_hand(hand):
    """Everything a template needs to draw one finished hand and explain who won it."""
    if not hand.server_seed_revealed:
        raise ValueError('This hand is still being played.')
    player = _side(hand.player_cards)
    dealer = _side(hand.dealer_cards)
    prize_waiting = (
        hand.settlement_status == DecPokerHand.SETTLEMENT_STATUS_SETTLING and bool(hand.reward_status)
    )
    settled = hand.settlement_status == DecPokerHand.SETTLEMENT_STATUS_SETTLED
    known = settled or prize_waiting
    won = hand.result == DecPokerHand.RESULT_WIN
    return {
        'hand': hand,
        'player': player,
        'dealer': dealer,
        'settled': known,
        'prize_waiting': prize_waiting,
        'prize_needs_evr': prize_waiting and hand.settlement_error == PRIZE_NEEDS_EVR,
        'on_hold': hand.settlement_status == DecPokerHand.SETTLEMENT_STATUS_RECONCILIATION_REQUIRED,
        'won': won,
        # An unfinished payment never paid out, so it must not be shown as a win.
        'result_label': ('Won' if won else 'Lost') if known else 'Not completed',
        'result_class': ('win' if won else 'lose') if known else 'open',
        'reason': _outcome_reason(player, dealer, won),
        'choice': _choice_label(hand),
        'bonus': bonus_label((hand.outcome_detail or {}).get('bonus')),
    }


def result_felt(shown, prize, *, stage=''):
    """The felt after a hand of either game. prize is the amount with its currency."""
    if shown.get('on_hold'):
        headline = 'This hand is on hold'
        reason = "We couldn't confirm one of its payments. Someone has to check it before anything else is paid."
    else:
        headline = f'You won {prize}' if shown['won'] else 'The dealer wins'
        reason = shown['reason']
    notes = [shown['choice'], shown['bonus'] if shown['won'] else '']
    if shown.get('prize_waiting'):
        notes.append(
            'Your prize is safe, but your wallet has too little EVR for the network fee. '
            'Add a little EVR and it is sent automatically'
            if shown.get('prize_needs_evr') else 'Your prize is on its way'
        )
    return {
        'state': 'done',
        'stage': stage,
        'won': shown['won'] and not shown.get('on_hold'),
        'headline': headline,
        'reason': reason,
        'note': '. '.join(note for note in notes if note),
        'player': shown['player'],
        'dealer': shown['dealer'],
    }


def choice_felt(cards, *, second_bet, stage=''):
    """The felt while the player chooses. It knows nothing about the hidden cards."""
    return {
        'state': 'choose',
        'stage': stage,
        'headline': 'Your move',
        'reason': f"You have {_describe(cards)}. The dealer's cards stay hidden until you choose.",
        'note': (
            f'If you win with these cards you get a bonus. {bonus_label(dec_rules.bonus_for(cards))}'
            if dec_rules.bonus_for(cards) else ''
        ),
        'player': _side(cards),
        'choices': [
            {'value': 'stand', 'title': 'Stand', 'hint': 'Keep both cards.'},
            {'value': 'double', 'title': 'Double', 'hint': f'Pay another {second_bet}. A win pays twice as much.'},
            *(
                {
                    'value': f'swap-{index}',
                    'title': f'Swap the {card_name(card)}',
                    'hint': 'Get the next card from the deck instead.',
                }
                for index, card in enumerate(cards)
            ),
        ],
    }


def waiting_felt(is_open):
    return {
        'state': 'empty',
        'headline': 'Ready when you are' if is_open else 'This table is closed',
        'reason': (
            'Your cards appear here after you press Deal.' if is_open
            else 'No new hands can be played here right now.'
        ),
    }


def parse_choice(value):
    """Turn a choice button's value into (choice, card to swap)."""
    choice, _separator, index = str(value or '').partition('-')
    return choice, int(index) if index in ('0', '1') else None


def dec_poker_win_percent(instance):
    odds = dec_rules.best_play_report(f'{instance.reward_per_win:f}', instance.reward_asset_units)
    return round(odds['win_probability'] * 100)


def best_play_tip(strategy):
    """The short advice, but only where the published best play is the usual one."""
    standard = dec_rules.published_strategy(dec_rules.best_play_report('1', 8))
    return BEST_PLAY_TIP if strategy == standard else ''


def describe_practice_hand(hand):
    won = hand.result == DecPokerHand.RESULT_WIN
    player, dealer = _side(hand.player_cards), _side(hand.dealer_cards)
    return {
        'hand': hand,
        'player': player,
        'dealer': dealer,
        'won': won,
        'result_label': 'Won' if won else 'Lost',
        'result_class': 'win' if won else 'lose',
        'reason': _outcome_reason(player, dealer, won),
        'choice': _choice_label(hand),
        'bonus': bonus_label(hand.bonus),
    }


def practice_advice(hand, prize_per_win):
    """What the exact odds would have advised for this practice hand."""
    choice, index = dec_rules.best_choice(hand.dealt_cards, prize_per_win, 0)
    if choice == hand.choice and index in (None, hand.swapped_index):
        return 'That was the best choice for those cards.'
    best = {
        dec_rules.CHOICE_STAND: 'to stand',
        dec_rules.CHOICE_DOUBLE: 'to double',
    }.get(choice) or f'to swap the {card_name(hand.dealt_cards[index])}'
    return f'Over many hands, the choice that wins the most for each chip you bet is {best}.'
