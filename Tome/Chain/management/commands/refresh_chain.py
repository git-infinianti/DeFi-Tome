"""Find out what became of transactions that are still open: of the Counting House, the games, clubs and gifts. Was refresh_practice."""
from django.core.management.base import BaseCommand

from Chain.actions import refresh_actions
from Chain.models import ChainAction
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, using_network_mode


class Command(BaseCommand):
    help = 'Ask the network about unfinished transactions, and send lost ones again.'

    def add_arguments(self, parser):
        parser.add_argument('--network', choices=['mainnet', 'testnet'], help='Optional network filter.')

    def handle(self, *args, **options):
        networks = [options['network']] if options['network'] else [NETWORK_TESTNET, NETWORK_MAINNET]
        for network in networks:
            with using_network_mode(network):
                refresh_actions(limit=500)
        waiting = ChainAction.objects.filter(network_mode__in=networks, status__in=ChainAction.OPEN_STATUSES).count()
        self.stdout.write(f'{waiting} transactions are waiting for a block.')
