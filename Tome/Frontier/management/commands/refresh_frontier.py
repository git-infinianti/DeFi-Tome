"""Settle what is on its way to and from the towns, and let time pass in them while nobody looks."""
import logging

from django.core.management.base import BaseCommand

from Frontier import open as opening, play, wharf
from Frontier.models import Land
from Frontier.turn import take_turn
from Practice.actions import refresh_actions
from Quibloom import uptime
from Settings.networks import site_network
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, using_network_mode

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        'Settle unfinished payments of the towns on both networks, open towns that are ready, and let time pass in the open ones of '
        'the network that the site is on: storms, wages, loans, expeditions and the war for the regions.'
    )

    def handle(self, *args, **options):
        self.problems = 0
        for network in (NETWORK_TESTNET, NETWORK_MAINNET):
            with using_network_mode(network):
                self.safely(f'The payments on {network}', lambda: refresh_actions(limit=500))
                for land in Land.objects.here().exclude(status=Land.STATUS_FAILED).select_related('pot'):
                    self.safely(f'{land} on {network}', lambda: self.settle(land))
        ticked = 0
        # On the other network time stands still.
        with using_network_mode(site_network()):
            for land in Land.objects.here().filter(status=Land.STATUS_OPEN):
                ticked += self.safely(f'The time in {land}', lambda: self.tick(land)) or 0
        self.stdout.write(f'Time passed in {ticked} towns. {self.problems} problems, which are in the log.')

    def safely(self, what, do):
        """One town that has a problem must not keep the others waiting."""
        try:
            return do()
        except Exception:
            self.problems += 1
            logger.exception('%s could not be kept up to date.', what)

    def settle(self, land):
        opening.refresh_land(land)
        wharf.settle(land)

    def tick(self, land):
        uptime.ensure()
        with take_turn(land) as turn:
            play.tick(turn)
        return 1
