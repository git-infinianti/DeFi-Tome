import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles.management.commands.runserver import Command as RunserverCommand
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils.autoreload import DJANGO_AUTORELOAD_ENV


class Command(RunserverCommand):
    help = 'Starts the development server, first updating an existing database that is out of date.'

    def handle(self, *args, **options):
        # Only on a fresh start: a reload can happen while git is still replacing files.
        if settings.DEBUG and os.environ.get(DJANGO_AUTORELOAD_ENV) != 'true':
            self.update_database()
        super().handle(*args, **options)

    def inner_run(self, *args, **options):
        # Sales for bitcoin must go on while nobody has a page open.
        from Lightning.worker import start_in_background
        start_in_background()
        # The pets have to know that players can visit, even before anybody does.
        from Quibloom import uptime
        uptime.start()
        from Settings.jobs import start_in_background as start_jobs
        start_jobs()
        super().inner_run(*args, **options)

    def update_database(self):
        """Back up and migrate an existing SQLite database when the code is newer than it."""
        if connection.vendor != 'sqlite' or connection.is_in_memory_db():
            return
        database = Path(connection.settings_dict['NAME'])
        if not database.exists():
            return
        executor = MigrationExecutor(connection)
        applied = executor.loader.applied_migrations
        if not applied or not executor.migration_plan(executor.loader.graph.leaf_nodes()):
            return

        backup = self.back_up(database)
        self.stdout.write(f'The database is older than the code. Saved a copy to {backup}, now updating it.')
        encrypts_wallets = ('Wallet', '0021_encrypt_existing_secrets') not in applied
        call_command('migrate', interactive=False, verbosity=0)
        self.stdout.write(self.style.SUCCESS('The database is up to date.'))
        if encrypts_wallets and not settings.WALLET_ENCRYPTION_KEYS:
            self.stdout.write(self.style.WARNING(
                'Wallets are now encrypted with a key made from DJANGO_SECRET_KEY. '
                'Keep that setting unchanged, or the wallets cannot be opened.'
            ))

    def back_up(self, database):
        folder = settings.PROJECT_ROOT / 'backups' / f'{datetime.now():%Y-%m-%d-%H%M%S}'
        folder.mkdir(parents=True)
        folder.chmod(0o700)
        backup = folder / 'db.sqlite3'
        with closing(sqlite3.connect(database, timeout=30)) as live, closing(sqlite3.connect(backup)) as copy:
            live.backup(copy)
        return backup
