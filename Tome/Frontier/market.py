"""The stalls: one for each good, where it is traded for the coin."""
from .options import PERCENT, Option  # noqa: F401

OPTIONS = (
)

ACTIONS = {}


def state(turn):
    return {}


def spot(land, good):
    """How many coins one of a good costs right now, as a Fraction. None while the stall is empty."""
    return None


def reward(turn, good, sats):
    """Give coins from the chest to everyone who stocks a stall, by their share."""
