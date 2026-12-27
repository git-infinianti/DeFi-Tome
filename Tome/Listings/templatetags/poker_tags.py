from django import template

from Listings.dec_display import card_name


register = template.Library()

# Column and row of each card in static/images/PlayingCards.webp.
SPRITE_RANKS = ('A', '2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K')
SPRITE_SUITS = ('C', 'H', 'S', 'D')


@register.inclusion_tag('listings/_playing_card.html')
def playing_card(card, unused=False, order=0):
    rank, suit = str(card.get('rank')), str(card.get('suit'))
    known = rank in SPRITE_RANKS and suit in SPRITE_SUITS
    return {
        'known': known,
        'name': card_name(card),
        'unused': unused,
        'order': order,
        'column': SPRITE_RANKS.index(rank) if known else 0,
        'row': SPRITE_SUITS.index(suit) if known else 0,
    }
