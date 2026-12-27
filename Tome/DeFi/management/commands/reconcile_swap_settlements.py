from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from DeFi.models import SwapOffer
from DeFi.settlement_recovery import recover_swap_settlements, release_offer_by_operator


class Command(BaseCommand):
    help = 'Complete or release atomic swaps whose settlement was interrupted.'

    def add_arguments(self, parser):
        parser.add_argument('--network', choices=['mainnet', 'testnet'], help='Optional network filter.')
        parser.add_argument('--limit', type=int, default=200, help='Maximum offers to check.')
        parser.add_argument(
            '--min-age-minutes',
            type=int,
            default=10,
            help='Ignore settlements that changed more recently than this.',
        )
        parser.add_argument(
            '--rebroadcast',
            action='store_true',
            help='Re-send signed swaps the network does not have. Without this nothing is broadcast.',
        )
        parser.add_argument(
            '--max-rebroadcast-age-hours',
            type=int,
            default=24,
            help='Never re-send a settlement that started longer ago than this.',
        )
        parser.add_argument(
            '--release-offer',
            type=int,
            metavar='ID',
            help='Release one settling offer after checking by hand that it did not settle.',
        )

    def handle(self, *args, **options):
        offer_id = options['release_offer']
        if offer_id is not None:
            try:
                result = release_offer_by_operator(offer_id)
            except SwapOffer.DoesNotExist as exc:
                raise CommandError(f'Swap offer {offer_id} does not exist.') from exc
            except ValueError as exc:
                raise CommandError(str(exc)) from exc
            self.stdout.write(f'offer {offer_id}: {result}')
            return

        results = recover_swap_settlements(
            network_mode=options['network'],
            limit=options['limit'],
            min_age_minutes=options['min_age_minutes'],
            rebroadcast=options['rebroadcast'],
            max_rebroadcast_age_hours=options['max_rebroadcast_age_hours'],
        )
        for checked_id, result in results:
            self.stdout.write(f'offer {checked_id}: {result}')
        counts = Counter(result for _offer_id, result in results)
        summary = ', '.join(f'{name}={count}' for name, count in sorted(counts.items())) or 'nothing to do'
        self.stdout.write(self.style.SUCCESS(f'Checked {len(results)} settling offer(s): {summary}.'))
