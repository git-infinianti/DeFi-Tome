"""Keep sales and purchases for bitcoin moving."""
from django.core.management.base import BaseCommand

from Lightning import worker


class Command(BaseCommand):
    help = 'Move Lightning sales and purchases along until stopped, or once with --once.'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='Do one round and stop.')

    def handle(self, *args, **options):
        if options['once']:
            worker.run_once()
            self.stdout.write('Done.')
            return
        self.stdout.write('Working on Lightning sales. Press Control-C to stop.')
        try:
            worker.run_forever()
        except KeyboardInterrupt:
            pass
