from django.core.management.base import BaseCommand, CommandError

from Settings.evr_price import refresh


class Command(BaseCommand):
    help = 'Refresh the shared public EVR/USD price reference for both networks.'

    def handle(self, *args, **options):
        try:
            failures = refresh()
        except (OSError, ValueError) as exc:
            raise CommandError('Could not write the EVR price snapshot.') from exc
        if failures:
            self.stderr.write('EVR price source unavailable: ' + ', '.join(failures) + '. Last known quotes retained.')
        if len(failures) == 2:
            raise CommandError('Neither public EVR price source responded with a valid quote.')
        self.stdout.write('EVR/USD reference refreshed.' + (
            ' Unavailable: ' + ', '.join(failures) + '.' if failures else ' Both sources responded.'))
