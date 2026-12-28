"""The rules of the dealer game, without any database, payment or web code.

Two versions exist. Version 1 dealt and decided a hand in one step. Version 2 lets
the player look at two cards and then stand, swap one card, or double the bet.
Never change a released version: old hands are checked against it.
"""

import hashlib
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from itertools import combinations
from math import comb


RULE_VERSION_1 = "dec_poker_payout_v1"
RULE_VERSION_2 = "dec_poker_payout_v2"

CHOICE_STAND = "stand"
CHOICE_SWAP = "swap"
CHOICE_DOUBLE = "double"
CHOICES = (CHOICE_STAND, CHOICE_SWAP, CHOICE_DOUBLE)

MAXIMUM_BET_MULTIPLE = 10

BONUS_HIGH_PAIR = "high_pair"
BONUS_IN_A_ROW = "in_a_row"
BONUS_SUITED = "suited"
# Best first. Only one bonus counts, and only on a win.
BONUSES = (
    (BONUS_HIGH_PAIR, Fraction(2)),
    (BONUS_IN_A_ROW, Fraction(3, 2)),
    (BONUS_SUITED, Fraction(3, 2)),
)
BONUS_MULTIPLIERS = dict(BONUSES)
HIGHEST_BONUS = max(BONUS_MULTIPLIERS.values())
HIGH_PAIR_FROM = 11
STRATEGY_OBJECTIVE = "highest_average_prize_per_evr_bet"

SUITS = ("C", "D", "H", "S")
RANKS = ("A", "K", "Q", "J", "10", "9", "8", "7", "6", "5", "4", "3", "2")
RANK_VALUES = {rank: 14 - index for index, rank in enumerate(RANKS)}


def card_deck():
    return [{"rank": rank, "suit": suit} for suit in SUITS for rank in RANKS]


def rank_value(rank):
    return RANK_VALUES.get(str(rank), 0)


def two_card_score(cards):
    values = sorted([rank_value(card.get("rank")) for card in cards], reverse=True)
    is_pair = len(values) == 2 and values[0] == values[1]
    if is_pair:
        return (2, values[0], values[1])
    return (1, values[0], values[1])


def best_two_card_score(cards):
    if len(cards) < 2:
        raise ValueError("At least two cards are required to calculate a poker score.")
    return max(two_card_score(pair) for pair in combinations(cards, 2))


def sha256_hex(value):
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def shuffled_deck(server_seed, client_seed, nonce):
    """The same three inputs always give the same order of cards."""
    def position(card):
        return sha256_hex(f"{server_seed}:{client_seed}:{nonce}:{card['rank']}{card['suit']}")

    return sorted(card_deck(), key=position)


def bonus_for(cards):
    """The best bonus these two cards earn if they win, or an empty string."""
    high, low = sorted((rank_value(card["rank"]) for card in cards), reverse=True)
    if high == low:
        return BONUS_HIGH_PAIR if high >= HIGH_PAIR_FROM else ""
    # An ace stands next to a king and also next to a two.
    if high - low == 1 or (high, low) == (14, 2):
        return BONUS_IN_A_ROW
    return BONUS_SUITED if cards[0]["suit"] == cards[1]["suit"] else ""


def opening_cards(server_seed, client_seed, nonce):
    """What the player may see before choosing."""
    return shuffled_deck(server_seed, client_seed, nonce)[:2]


def play_out(server_seed, client_seed, nonce, choice, swap_index=None):
    """Finish a version 2 hand. The result holds cards nobody may see before the choice.

    The shuffle gives the player cards 1 and 2 and the dealer cards 3 to 5. Card 6 is
    the replacement when the player swaps.
    """
    if choice not in CHOICES:
        raise ValueError("Choose to stand, swap a card or double.")
    if choice == CHOICE_SWAP and swap_index not in (0, 1):
        raise ValueError("Choose which of your two cards to swap.")
    deck = shuffled_deck(server_seed, client_seed, nonce)
    player_cards = deck[:2]
    if choice == CHOICE_SWAP:
        player_cards[swap_index] = deck[5]
    dealer_cards = deck[2:5]
    player_score = two_card_score(player_cards)
    dealer_score = best_two_card_score(dealer_cards)
    won = player_score > dealer_score
    return {
        "dealt_cards": deck[:2],
        "player_cards": player_cards,
        "dealer_cards": dealer_cards,
        "player_score": player_score,
        "dealer_score": dealer_score,
        "won": won,
        "bonus": bonus_for(player_cards) if won else "",
        "fairness_digest": sha256_hex(f"{server_seed}:{client_seed}:{nonce}"),
    }


def prize_amount(prize_per_minimum_bet, minimum_bet, bet, units, *, bonus="", doubled=False):
    """The prize for a win, rounded down to what the reward token can express.

    bet is the opening bet. Doubling is a flag, because it doubles both.
    """
    exact = (
        Fraction(Decimal(str(prize_per_minimum_bet)))
        * Fraction(Decimal(str(bet)))
        / Fraction(Decimal(str(minimum_bet)))
        * BONUS_MULTIPLIERS.get(bonus, 1)
        * (2 if doubled else 1)
    )
    steps = exact * 10 ** int(units)
    return Decimal(steps.numerator // steps.denominator).scaleb(-int(units))


def largest_prize(prize_per_minimum_bet, minimum_bet, bet, units):
    best_bonus = max(BONUS_MULTIPLIERS, key=BONUS_MULTIPLIERS.get)
    return prize_amount(prize_per_minimum_bet, minimum_bet, bet, units, bonus=best_bonus, doubled=True)


# ---------- Exact odds ----------
#
# Everything below counts every possible deal; nothing is sampled.

STAND_DEALS = comb(50, 3)
SWAP_DEALS = 50 * comb(49, 3)
DECK_SIZE = 52


def _winning_dealer_deals(first, second, removed_ranks):
    """How many three-card dealer hands lose to these two ranks.

    removed_ranks lists every card known to be out of the deck, by rank.
    """
    left = {value: 4 for value in range(2, 15)}
    for value in removed_ranks:
        left[value] -= 1
    high, low = max(first, second), min(first, second)

    def different(limit, size):
        """Ways to pick `size` cards of different ranks below `limit`."""
        ways = [1, 0, 0, 0]
        for value in range(2, limit):
            for count in range(3, 0, -1):
                ways[count] += ways[count - 1] * left[value]
        return ways[size]

    if high == low:
        cards = sum(left.values())
        lower_pairs = sum(
            comb(left[value], 2) * (cards - left[value]) + comb(left[value], 3)
            for value in range(2, high)
        )
        return different(15, 3) + lower_pairs
    return different(high, 3) + left[high] * different(low, 2)


def starting_hands():
    """The 169 different starting hands as (name, two example cards, how many deals look like it)."""
    for index, high in enumerate(RANKS):
        yield f"{high}{high}", ({"rank": high, "suit": "S"}, {"rank": high, "suit": "H"}), 6
        for low in RANKS[index + 1:]:
            yield f"{high}{low} suited", ({"rank": high, "suit": "S"}, {"rank": low, "suit": "S"}), 4
            yield f"{high}{low}", ({"rank": high, "suit": "S"}, {"rank": low, "suit": "H"}), 12


@lru_cache(maxsize=1)
def _hand_counts():
    """For every starting hand: winning deals by bonus, for standing and for each swap."""
    rows = []
    for name, cards, weight in starting_hands():
        ranks = [rank_value(card["rank"]) for card in cards]
        stand = {bonus_for(cards): _winning_dealer_deals(*ranks, ranks)}
        swaps = []
        for index in (0, 1):
            kept = cards[1 - index]
            wins = {}
            for card in card_deck():
                if card in cards:
                    continue
                pair = (kept, card)
                value = rank_value(card["rank"])
                bonus = bonus_for(pair)
                wins[bonus] = wins.get(bonus, 0) + _winning_dealer_deals(
                    rank_value(kept["rank"]), value, [*ranks, value],
                )
            swaps.append(wins)
        rows.append((name, cards, weight, stand, swaps))
    return tuple(rows)


def _average(wins, deals, prizes):
    return sum((Fraction(count, deals) * prizes[bonus] for bonus, count in wins.items()), Fraction(0))


@lru_cache(maxsize=64)
def best_play_report(prize_per_minimum_bet, units):
    """Exact odds at the smallest bet for a player who always makes the best choice.

    The best choice is the one that earns the highest average prize for every EVR
    bet, counting the second bet of a double. It does not depend on what the reward
    token is worth.
    """
    prizes = {
        bonus: Fraction(prize_amount(prize_per_minimum_bet, 1, 1, units, bonus=bonus))
        for bonus in ("", *BONUS_MULTIPLIERS)
    }
    doubled_prizes = {
        bonus: Fraction(prize_amount(prize_per_minimum_bet, 1, 1, units, bonus=bonus, doubled=True))
        for bonus in ("", *BONUS_MULTIPLIERS)
    }
    deals = comb(DECK_SIZE, 2)
    options = []
    for name, cards, weight, stand, swaps in _hand_counts():
        plays = [
            # choice, card to swap, chance to win, average prize, bets paid
            (CHOICE_STAND, None, Fraction(sum(stand.values()), STAND_DEALS),
             _average(stand, STAND_DEALS, prizes), 1),
            (CHOICE_DOUBLE, None, Fraction(sum(stand.values()), STAND_DEALS),
             _average(stand, STAND_DEALS, doubled_prizes), 2),
        ]
        for index, wins in enumerate(swaps):
            plays.append((
                CHOICE_SWAP, index, Fraction(sum(wins.values()), SWAP_DEALS),
                _average(wins, SWAP_DEALS, prizes), 1,
            ))
        options.append((name, cards, weight, plays))

    # Raise the target until no choice can beat it; the last target is the exact best ratio.
    ratio = Fraction(0)
    while True:
        chosen = [
            (name, cards, weight, max(plays, key=lambda play: play[3] - ratio * play[4]))
            for name, cards, weight, plays in options
        ]
        prize = sum(weight * play[3] for _name, _cards, weight, play in chosen)
        bets = sum(weight * play[4] for _name, _cards, weight, play in chosen)
        if prize == ratio * bets:
            break
        ratio = prize / bets

    win = sum((weight * play[2] for _name, _cards, weight, play in chosen), Fraction(0)) / deals
    return {
        "win_probability": win,
        "average_prize_per_hand": Fraction(prize) / deals,
        "average_bets_per_hand": Fraction(bets, deals),
        "average_prize_per_bet": ratio,
        "choices": {name: (play[0], play[1], cards) for name, cards, _weight, play in chosen},
    }


def starting_hand_name(cards):
    high, low = sorted(cards, key=lambda card: rank_value(card["rank"]), reverse=True)
    name = f"{high['rank']}{low['rank']}"
    return f"{name} suited" if high["suit"] == low["suit"] else name


def best_choice(cards, prize_per_minimum_bet, units):
    """The best choice for two dealt cards, and which of them to swap."""
    choice, index, examples = best_play_report(str(prize_per_minimum_bet), units)["choices"][
        starting_hand_name(cards)
    ]
    if choice != CHOICE_SWAP:
        return choice, None
    ranks = [card["rank"] for card in cards]
    return choice, ranks.index(examples[index]["rank"])


def published_strategy(report):
    """The best play in the form that goes into the payout table."""
    doubles, swaps = [], []
    for name, (choice, index, cards) in report["choices"].items():
        if choice == CHOICE_DOUBLE:
            doubles.append(name)
        elif choice == CHOICE_SWAP:
            swaps.append(f"{name}: {cards[index]['rank']}")
    return {
        "objective": STRATEGY_OBJECTIVE,
        "double": doubles,
        "swap": swaps,
        "otherwise": CHOICE_STAND,
    }
