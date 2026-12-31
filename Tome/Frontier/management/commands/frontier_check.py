"""Check the public record of a town, from any copy of DeFi Tome: python manage.py frontier_check town-1-record.jsonl"""
import tempfile
from pathlib import Path
from types import SimpleNamespace

from django.core.management.base import BaseCommand, CommandError

from Frontier import deeds, guards
from Practice.chain import PracticeError, to_amount

AT_ONCE = 2000


class Command(BaseCommand):
    help = 'Do everything in the record of a town again, in a database that is deleted afterwards.'

    def add_arguments(self, parser):
        parser.add_argument('file')

    def handle(self, *args, file, **options):
        try:
            texts = [line for line in Path(file).read_text(encoding='utf-8').split('\n') if line]
        except (OSError, UnicodeDecodeError) as exc:
            raise CommandError(f'This file can\'t be read: {exc}') from exc
        if not texts:
            raise CommandError('This file is empty.')
        digests = ['', *map(deeds.digest, texts)]
        rows = [(number, text, digests[number - 1]) for number, text in enumerate(texts, 1)]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            town, done = SimpleNamespace(pk=1, number=0), {}
            while town.number < len(rows):
                try:
                    done = guards.replay(town, rows[town.number:town.number + AT_ONCE], Path(folder))
                except PracticeError as exc:
                    raise CommandError(str(exc)) from exc
                if done['problem']:
                    raise CommandError(f'This record is WRONG. {done["problem"]} The {done["number"]} entries before that are right.')
                town.number = done['number']
                self.stdout.write(f'{town.number} of {len(rows)} entries are right.')
        for unit, sats in done['held'].items():
            self.stdout.write(f'The town has to hold {to_amount(sats).normalize():f} {unit}.')
        self.stdout.write(self.style.SUCCESS(f'All of it is right. The fingerprint of entry {len(rows)} is {digests[-1]}'))
