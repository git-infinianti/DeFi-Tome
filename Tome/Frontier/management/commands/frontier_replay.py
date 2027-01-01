"""Do the deeds of a town again, in a database of its own. guards.replay() starts this with that database; nobody else has to."""
import json
import sys

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from Frontier import deeds
from Frontier.turn import totals

APPS = ('contenttypes', 'auth', 'Wallet', 'Practice', 'Quibloom', 'Frontier')
SECONDS = 20  # for one run. What is left comes next time


class Command(BaseCommand):
    help = 'Used by the site itself to check a town of another site. It never touches the database of this site.'

    def add_arguments(self, parser):
        parser.add_argument('--database', required=True, help='Has to be the one that is in use, so that this never runs in another one by mistake.')

    def handle(self, *args, database, **options):
        import time
        if str(connection.settings_dict['NAME']) != database:
            raise CommandError('This is another database.')
        end, asked = time.monotonic() + SECONDS, json.load(sys.stdin)
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA foreign_keys = OFF')
            cursor.execute('PRAGMA synchronous = OFF')
            # What the caller has to look up on the network for these deeds, also when that takes several tries.
            cursor.execute('CREATE TABLE IF NOT EXISTS replay_facts (number INTEGER PRIMARY KEY, held TEXT)')
        done, problem, town = self.number(), '', None
        if done:
            self.update_tables()
        for number, text, before in asked['deeds']:
            if number <= done or time.monotonic() > end:
                continue
            if number != done + 1:
                problem = f'Deed {done + 1} is missing.'
                break
            try:
                with transaction.atomic():
                    if number == 1:
                        self.make_tables()
                        town = deeds.Replay(text)
                        body = json.loads(text)
                    else:
                        town = town or deeds.Replay()
                        body = town.do(text, number, before)
                    if body['what'] == 'guarded':
                        self.write_fact(number, totals(town.land))
                    with connection.cursor() as cursor:
                        cursor.execute(f'PRAGMA user_version = {number:d}')
            except deeds.Broken as exc:
                problem = str(exc)
                break
            done = number
        held = totals(town.land) if town else {}
        with connection.cursor() as cursor:
            cursor.execute('SELECT number, held FROM replay_facts')
            facts = {number: json.loads(text) for number, text in cursor.fetchall()}
        self.stdout.write(json.dumps({'number': done, 'problem': problem, 'facts': facts, 'held': held}))

    def write_fact(self, number, held):
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO replay_facts VALUES (%s, %s)', [number, json.dumps(held)])

    def number(self):
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA user_version')
            return cursor.fetchone()[0]

    def update_tables(self):
        """A town that was followed by an older version of the site gets the tables and columns that came since. Migrations never run here."""
        models = list(apps.get_app_config('Frontier').get_models(include_auto_created=True))
        editor = connection.schema_editor(atomic=False)
        editor.deferred_sql = []
        with connection.cursor() as cursor:
            there = set(connection.introspection.table_names(cursor))
            for model in models:
                table = model._meta.db_table
                if table not in there:
                    sql, params = editor.table_sql(model)
                    cursor.execute(sql, params or None)
                    continue
                columns = {column.name for column in connection.introspection.get_table_description(cursor, table)}
                for field in model._meta.local_concrete_fields:
                    if field.column not in columns:
                        sql, params = editor.column_sql(model, field, include_default=True)
                        cursor.execute(f'ALTER TABLE "{table}" ADD COLUMN "{field.column}" {sql}', params or None)
            self.make_indexes(cursor)

    def make_tables(self):
        """Without what other parts of the site need, and without rules between tables: there is nothing but the town here."""
        models = [model for label in APPS for model in apps.get_app_config(label).get_models(include_auto_created=True)]
        # Used without entering it: it would look for rules between tables that are left out here.
        editor = connection.schema_editor(atomic=False)
        editor.deferred_sql = []
        with connection.cursor() as cursor:
            for model in models:
                sql, params = editor.table_sql(model)
                cursor.execute(sql, params or None)
            self.make_indexes(cursor)

    def make_indexes(self, cursor):
        """Every town looks things up by these."""
        for model in apps.get_app_config('Frontier').get_models():
            for field in model._meta.concrete_fields:
                if field.is_relation or field.db_index:
                    table, column = model._meta.db_table, field.column
                    cursor.execute(f'CREATE INDEX IF NOT EXISTS "{table}_{column}" ON "{table}" ("{column}")')
