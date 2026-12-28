import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from django.conf import settings
from django.core.management import get_commands
from django.test import SimpleTestCase

START = (
    'from unittest import mock; from django.core.management import call_command; '
    'from django.contrib.staticfiles.management.commands.runserver import Command; '
    "p = mock.patch.object(Command, 'run'); p.start(); call_command('runserver', '--noreload')"
)


class RunserverDatabaseUpdateTests(SimpleTestCase):
    """Run in separate processes, because these need a real database file."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.database = self.folder / 'db.sqlite3'
        self.backups = settings.PROJECT_ROOT / 'backups'
        self.known_backups = set(self.backups.glob('*'))
        self.addCleanup(self.remove_new_backups)

    def new_backups(self):
        return set(self.backups.glob('*')) - self.known_backups

    def remove_new_backups(self):
        for folder in self.new_backups():
            shutil.rmtree(folder)
        if not self.known_backups and self.backups.exists():
            self.backups.rmdir()

    def manage(self, *command, **environment):
        result = subprocess.run(
            [sys.executable, 'manage.py', *command], cwd=settings.BASE_DIR, text=True, capture_output=True,
            env={
                **os.environ, 'DJANGO_DEBUG': 'True', 'WALLET_ENCRYPTION_KEYS': '',
                'DJANGO_DATABASE_PATH': str(self.database), **environment,
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def applied(self, database):
        with closing(sqlite3.connect(database)) as connection:
            return set(connection.execute('SELECT app, name FROM django_migrations'))

    def test_the_site_command_replaces_the_django_one(self):
        self.assertEqual(get_commands()['runserver'], 'Settings')

    def test_an_old_database_is_backed_up_and_updated_once(self):
        latest = ('Wallet', '0021_encrypt_existing_secrets')
        self.manage('migrate', 'Wallet', '0019', '--verbosity=0')

        output = self.manage('shell', '--no-imports', '-c', START)
        self.assertIn('The database is up to date.', output)
        self.assertIn('Keep that setting unchanged', output)
        self.assertIn(latest, self.applied(self.database))
        (folder,) = self.new_backups()
        self.assertNotIn(latest, self.applied(folder / 'db.sqlite3'))

        self.assertEqual(self.manage('shell', '--no-imports', '-c', START).strip(), '')
        self.assertEqual(self.new_backups(), {folder})

    def test_a_server_without_debug_is_not_changed(self):
        self.manage('migrate', 'Wallet', '0019', '--verbosity=0')
        before = self.applied(self.database)
        self.manage(
            'shell', '--no-imports', '-c', START, DJANGO_DEBUG='False', DJANGO_SECRET_KEY='x' * 50,
            EVRMORE_AUTH_JWT_SECRET='x' * 50, WALLET_ENCRYPTION_KEYS='A' * 43 + '=',
        )
        self.assertEqual(self.applied(self.database), before)
        self.assertFalse(self.new_backups())
