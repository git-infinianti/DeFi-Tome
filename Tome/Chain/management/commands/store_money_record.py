"""Store the statements of the money record that waited while file storage (IPFS) was off."""
from django.core.management.base import BaseCommand

from Chain import ledger
from Chain.models import LedgerEntry


class Command(BaseCommand):
    help = 'Store waiting statements of the money record on IPFS, and check that the record adds up.'

    def handle(self, *args, **options):
        stored = ledger.store_waiting(limit=1000)
        waiting = LedgerEntry.objects.filter(cid='').count()
        broken = ledger.check(LedgerEntry.objects.here().order_by('number'))
        self.stdout.write(f'Stored {stored} statement(s). {waiting} still wait for file storage.')
        if broken:
            self.stderr.write(f'The record does not add up from line {broken}.')
