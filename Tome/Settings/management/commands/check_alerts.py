from django.core.management.base import BaseCommand

from Settings import alerts


class Command(BaseCommand):
    help = ('Look for stuck payments and trades and for scheduled jobs or backups that stopped, and email staff about '
            'what is new. deploy/jobs.py runs this every 15 minutes.')

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only list the problems; record and send nothing.')

    def handle(self, *args, **options):
        problems = alerts.find_problems()
        for problem in problems:
            self.stdout.write(f'- {problem.message}')
        if options['dry_run']:
            self.stdout.write(f'{len(problems)} problem(s) found; nothing sent (dry run).')
            return
        from django.conf import settings
        if not settings.ALERTS_ENABLED:
            self.stdout.write(f'{len(problems)} problem(s) found; alerts are off (ALERTS_ENABLED).')
            return
        new, reminders, cleared = alerts.notify(problems)
        self.stdout.write(
            f'{len(problems)} problem(s) found; emailed {len(new)} new, {len(reminders)} reminder(s), '
            f'{len(cleared)} over.'
        )
