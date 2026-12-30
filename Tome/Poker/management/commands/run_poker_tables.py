from django.core.management.base import BaseCommand, CommandError

from Poker import payments, services
from Poker.models import PokerSeat, PokerTable


class Command(BaseCommand):
    help = 'Move Hold\'em tables on: expired turns, entry confirmations, refunds, prizes and tables nobody started.'

    def add_arguments(self, parser):
        parser.add_argument('--network', choices=['mainnet', 'testnet'], help='Optional network filter.')
        parser.add_argument(
            '--retry-table', type=int, metavar='ID',
            help='Send again the refunds and prize of one table that are marked for checking.',
        )
        parser.add_argument(
            '--release-entry', type=int, metavar='SEAT_ID',
            help='Free a seat whose entry payment the network does not have.',
        )

    def handle(self, *args, **options):
        if options['retry_table'] is not None:
            try:
                retried = payments.retry_checked_payouts(options['retry_table'])
            except PokerTable.DoesNotExist as exc:
                raise CommandError(f"Table {options['retry_table']} does not exist.") from exc
            self.stdout.write(f'{retried} payment(s) will be sent again.')
        if options['release_entry'] is not None:
            try:
                payments.release_missing_entry(options['release_entry'])
            except (PokerSeat.DoesNotExist, ValueError) as exc:
                raise CommandError(str(exc) or 'That seat does not exist.') from exc
            self.stdout.write('The seat was released.')

        here = {'network_mode': options['network']} if options['network'] else {}
        moved = problems = 0
        playing = PokerTable.objects.filter(status=PokerTable.STATUS_PLAYING, **here)
        for table_id in playing.values_list('pk', flat=True):
            try:
                moved += services.tick(table_id, finish_abandoned=True)
            except Exception as exc:
                problems += 1
                self.stderr.write(f'Table {table_id}: {exc}')
        cancelled = services.cancel_stale_tables()
        checked = 0
        for table_id in payments.tables_to_check().filter(**here).values_list('pk', flat=True):
            checked += 1
            try:
                problem = services.move_payments_on(table_id)
            except Exception as exc:
                problem = str(exc)
            if problem:
                problems += 1
                self.stderr.write(f'Table {table_id}: {problem}')
        to_check = (
            PokerSeat.objects.filter(entry_status=PokerSeat.ENTRY_CHECK).count()
            + PokerTable.objects.filter(prize_status=PokerTable.PRIZE_CHECK).count()
        )
        summary = (
            f'moved={moved} cancelled={cancelled} payment_tables={checked} '
            f'problems={problems} need_a_person={to_check}'
        )
        if problems:
            raise CommandError(summary)
        self.stdout.write(summary)
