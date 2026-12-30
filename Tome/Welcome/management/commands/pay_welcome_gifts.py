"""Pay the EVR that new accounts are waiting for."""
from django.core.management.base import BaseCommand, CommandError

from Practice.actions import refresh_actions
from Practice.chain import PracticeError
from Settings.networks import site_network
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, using_network_mode
from Welcome import gifts


class Command(BaseCommand):
    help = 'Pay new accounts out of the pool that admins fill. Only on the network that the site is on.'

    def add_arguments(self, parser):
        parser.add_argument('--network', choices=[NETWORK_MAINNET, NETWORK_TESTNET], help='Do nothing unless the site is on it.')

    def handle(self, *args, **options):
        network = site_network()
        if options['network'] not in (None, network):
            self.stdout.write(f'The site is on {network}, so nobody is paid here.')
            return
        with using_network_mode(network):
            refresh_actions(limit=500)
            total = 0
            try:
                while paid := gifts.pay():
                    total += paid
            except PracticeError as exc:
                raise CommandError(f'{total} new accounts were paid, then it stopped: {exc}') from exc
            self.stdout.write(f'{total} new accounts were paid. {gifts.in_line().count()} are in line.')
