"""Blocks of the Evrmore network as dice: the weather, and what ships find.

Whoever needs a draw first fixes everything else and names a block that nobody has mined yet: AHEAD blocks after the newest one.
Its hash decides. So neither the site nor anybody else knows the result before that block, and everybody can look it up after.
A block only counts once DEPTH more are on top of it, because the network can still swap the newest ones.

A turn never asks the node itself, as the whole site waits while it lasts. look() asks before, and Turn.draws has the answer.
"""
import time
from dataclasses import dataclass, field

from Practice.chain import PracticeError, call

from .network import on_its_network

AHEAD, DEPTH = 10, 6
STALE = 45 * 60  # seconds since the newest block


@dataclass(frozen=True)
class Draws:
    # The height of the newest block. None when the node did not answer: then nothing new is drawn, and what waits for a draw waits on.
    tip: int | None = None
    # Height -> hash, of the blocks that something in the town waits for.
    blocks: dict = field(default_factory=dict)

    @property
    def next(self):
        """The block for a draw that is asked for now."""
        return self.tip + AHEAD


NONE = Draws()


def waiting(land):
    """The heights that something in the town waits for."""
    from .models import Craft, Repair, Voyage, Weather
    ships = Voyage.objects.filter(land=land, status=Voyage.SAILING, secret='', draw_height__isnull=False)
    days = Weather.objects.filter(land=land, secret='', draw_height__isnull=False)
    crafts = [model.objects.filter(land=land, status=model.WORKING, secret='', draw_height__isnull=False) for model in (Craft, Repair)]
    return sorted({height for found in (ships, days, *crafts) for height in found.values_list('draw_height', flat=True)})


@on_its_network
def look(land):
    """What the network knows now. Outside of a turn."""
    try:
        tip = int(call('getblockcount'))
        # A node that is behind would name a block that others know already.
        if time.time() - int(call('getblock', call('getblockhash', tip))['time']) > STALE:
            return NONE
        return Draws(tip, {height: str(call('getblockhash', height)) for height in waiting(land) if height + DEPTH <= tip})
    except (PracticeError, TypeError, ValueError):
        return NONE
