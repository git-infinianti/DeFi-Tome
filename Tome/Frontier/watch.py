"""Guards, scouts and the prices that the lodge goes by."""
from .options import PERCENT, Option  # noqa: F401

OPTIONS = (
)

ACTIONS = {}


def state(turn):
    return {}


def safe_price(land, good):
    """The price that loans go by, in coins as a Fraction. None while there is none, and then nothing can be borrowed or sold."""
    return None


def shield(land):
    """The part of the damage of a storm that the guards prevent, as a Fraction from 0 to 1."""
    from fractions import Fraction
    return Fraction(0)
