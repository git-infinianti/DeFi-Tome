"""Find out what became of practice area transactions that are still open."""
from django.core.management.base import BaseCommand

from Practice.actions import refresh_actions
from Practice.models import ChainAction


class Command(BaseCommand):
    help = 'Ask the test network about unfinished practice transactions, and send lost ones again.'

    def handle(self, *args, **options):
        refresh_actions(limit=500)
        waiting = ChainAction.objects.filter(status__in=ChainAction.OPEN_STATUSES).count()
        self.stdout.write(f'{waiting} practice transactions are waiting for a block.')
