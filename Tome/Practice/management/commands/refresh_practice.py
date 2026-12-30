"""Find out what became of practice area transactions that are still open."""
from django.core.management.base import BaseCommand

from Practice.actions import refresh_actions
from Practice.models import ChainAction
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, using_network_mode


class Command(BaseCommand):
    help = 'Ask the network about unfinished practice transactions, and send lost ones again.'

    def add_arguments(self, parser):
        parser.add_argument('--network', choices=['mainnet', 'testnet'], help='Optional network filter.')

    def handle(self, *args, **options):
        networks = [options['network']] if options['network'] else [NETWORK_TESTNET, NETWORK_MAINNET]
        for network in networks:
            with using_network_mode(network):
                refresh_actions(limit=500)
        waiting = ChainAction.objects.filter(network_mode__in=networks, status__in=ChainAction.OPEN_STATUSES).count()
        self.stdout.write(f'{waiting} practice transactions are waiting for a block.')
