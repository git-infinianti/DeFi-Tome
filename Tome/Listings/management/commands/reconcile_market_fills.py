from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from Listings.fills import release_fill, settle_reconciled_fill
from Listings.models import MarketFillSettlement
from Tome.rpc_client import RPC, using_network_mode


NOT_FOUND_MARKERS = ('no such mempool', 'no information available')


def _is_txid(value):
    return len(value) == 64 and all(character in '0123456789abcdef' for character in value)


def _find_transaction(settlement, txid):
    """Return True if found, False if the node says it is unknown; raise otherwise."""
    try:
        with using_network_mode(settlement.trading_pair.network_mode):
            data = RPC.getrawtransaction(txid, True)
    except Exception as exc:
        message = str(exc).lower()
        # Without a transaction index "not found" says nothing about confirmed transactions.
        if 'txindex' not in message and any(marker in message for marker in NOT_FOUND_MARKERS):
            return False
        raise
    if not isinstance(data, dict) or str(data.get('txid') or '').lower() != txid:
        raise ValueError('The node returned unexpected transaction data.')
    return True


class Command(BaseCommand):
    help = (
        'Resolve order-book fills whose broadcast outcome is unknown. By default, records '
        'fills found on the network and lists the rest; it never releases or broadcasts anything.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--network', choices=['mainnet', 'testnet'], help='Optional network filter.')
        parser.add_argument('--limit', type=int, default=200, help='Maximum records to check.')
        parser.add_argument(
            '--min-age-minutes', type=int, default=10,
            help='Ignore fills still being broadcast that are newer than this.',
        )
        action = parser.add_mutually_exclusive_group()
        action.add_argument('--settle', type=int, metavar='ID', help='Record one fill using --txid.')
        action.add_argument(
            '--release', type=int, metavar='ID',
            help='Return one fill to the book after checking that it never settled.',
        )
        parser.add_argument('--txid', default='', help='Transaction id for --settle.')

    def handle(self, *args, **options):
        if options['settle'] is not None:
            return self._settle(self._get(options['settle']), options['txid'].strip().lower())
        if options['release'] is not None:
            return self._release(self._get(options['release']))

        cutoff = timezone.now() - timedelta(minutes=max(0, options['min_age_minutes']))
        settlements = MarketFillSettlement.objects.filter(
            status__in=MarketFillSettlement.OPEN_STATUSES,
        ).exclude(
            status=MarketFillSettlement.STATUS_BROADCASTING, created_at__gt=cutoff,
        ).select_related('trading_pair').order_by('created_at')
        if options['network']:
            settlements = settlements.filter(trading_pair__network_mode=options['network'])

        settled = waiting = 0
        for settlement in settlements[:max(1, options['limit'])]:
            txid = settlement.txid.lower()
            if not _is_txid(txid):
                reason = 'no transaction id was recorded'
            else:
                try:
                    if _find_transaction(settlement, txid):
                        settle_reconciled_fill(settlement, txid)
                        settled += 1
                        continue
                    reason = f'{txid} is unknown to the node'
                except Exception as exc:
                    reason = f'{txid} could not be checked: {exc}'
            waiting += 1
            self.stdout.write(self.style.WARNING(f'Fill {settlement.pk} needs an operator: {reason}.'))
        self.stdout.write(self.style.SUCCESS(f'Settled {settled} fill(s); {waiting} need an operator.'))

    def _get(self, pk):
        settlement = MarketFillSettlement.objects.select_related('trading_pair').filter(pk=pk).first()
        if settlement is None:
            raise CommandError(f'Fill {pk} does not exist.')
        if settlement.status not in MarketFillSettlement.OPEN_STATUSES:
            raise CommandError(f'Fill {pk} is already {settlement.status}.')
        return settlement

    def _found(self, settlement, txid):
        try:
            return _find_transaction(settlement, txid)
        except Exception as exc:
            raise CommandError(f'Could not check {txid}: {exc}') from exc

    def _settle(self, settlement, txid):
        if not _is_txid(txid):
            raise CommandError('--settle needs a 64-character --txid.')
        if not self._found(settlement, txid):
            raise CommandError(f'{txid} is unknown to the node, so the fill was not recorded.')
        settle_reconciled_fill(settlement, txid)
        self.stdout.write(self.style.SUCCESS(f'Settled fill {settlement.pk}.'))

    def _release(self, settlement):
        txid = settlement.txid.lower()
        if _is_txid(txid) and self._found(settlement, txid):
            raise CommandError(f'{txid} is on the network. Use --settle {settlement.pk} --txid {txid}.')
        release_fill(settlement, 'Released by an operator.')
        self.stdout.write(self.style.SUCCESS(f'Released fill {settlement.pk}.'))
