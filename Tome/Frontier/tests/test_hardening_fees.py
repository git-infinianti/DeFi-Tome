"""Hardening the town's fee paths: EVR that leaves a town."""
from Frontier import wharf
from Frontier.models import EVR
from Chain.chain import EVR as EVR_ASSET, ChainError, to_sats

from .network import NetworkCase
from .test_open import MIXED

class EvrTakeDustTests(NetworkCase):
    """EVR that leaves a town in pieces too small for the network is refused in words, and nothing is written down."""

    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)
        self.ledger[self.anna.username, EVR_ASSET] = to_sats(100)
        wharf.bring(self.land, self.anna, EVR, '1')
        self.confirm()

    def test_too_little_evr_is_refused(self):
        with self.assertRaisesMessage(ChainError, 'does not pass on less than'):
            wharf.take(self.land, self.anna, EVR, '0.000005')
        self.assertEqual(self.in_town(self.land, self.anna, EVR), 1)
        self.assertEqual(wharf.take(self.land, self.anna, EVR, '0.5').sats, to_sats('0.5'))
