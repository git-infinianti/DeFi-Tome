from django.core.management.base import BaseCommand, CommandError

from Listings.dec_hands import finish_waiting_hands, hold_lost_prizes


class Command(BaseCommand):
    help = 'Stand for dealer-game players who ran out of time, and send prizes that are still due.'

    def add_arguments(self, parser):
        parser.add_argument('--network', choices=['mainnet', 'testnet'], help='Optional network filter.')

    def handle(self, *args, **options):
        counts = finish_waiting_hands(network=options['network'])
        counts['held'] += hold_lost_prizes(options['network'])
        summary = ', '.join(f'{name} {count}' for name, count in counts.items())
        if counts['errors']:
            raise CommandError(f'Some hands could not be finished: {summary}')
        self.stdout.write(summary)
