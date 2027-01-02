from django.core.management.base import BaseCommand, CommandError

from Frontier.house.valuation import refresh_pools
from Tome.rpc_client import using_network_mode


class Command(BaseCommand):
    help = 'Refresh indicative direct EVR pool prices for one network (read-only).'

    def add_arguments(self, parser):
        parser.add_argument('--network', choices=['mainnet', 'testnet'], required=True)

    def handle(self, *args, **options):
        try:
            with using_network_mode(options['network']):
                problems = refresh_pools()
        except (OSError, ValueError) as exc:
            raise CommandError('Could not write the Counting House valuation snapshot.') from exc
        self.stdout.write(f'Counting House pool prices refreshed; {problems} unavailable pool(s).')
