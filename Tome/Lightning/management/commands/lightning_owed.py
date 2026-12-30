from django.core.management.base import BaseCommand

from Lightning import earnings
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, using_network_mode


class Command(BaseCommand):
    help = "Print how many sats on the site's Lightning node belong to sellers."

    def add_arguments(self, parser):
        parser.add_argument('--network', choices=(NETWORK_TESTNET, NETWORK_MAINNET), default=NETWORK_TESTNET)

    def handle(self, *args, **options):
        with using_network_mode(options['network']):
            self.stdout.write(str(earnings.owed()))
