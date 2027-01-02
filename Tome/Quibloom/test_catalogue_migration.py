from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from . import draw
from .models import Keeper
from .test_game import open_garden


class CatalogueMigrationTests(TransactionTestCase):
    before = [('Quibloom', '0010_families_and_retirement')]
    after = [('Quibloom', '0012_draw_block')]

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def _migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate(target)
        return MigrationExecutor(connection).loader.project_state(target).apps

    def test_existing_quibs_including_unpaid_draws_are_pinned_to_original_catalogue(self):
        garden = open_garden()
        keepers = [Keeper.objects.create(garden=garden, user=get_user_model().objects.create_user(f'keeper{i}'))
                   for i in range(6)]
        apps = self._migrate(self.before)
        Old = apps.get_model('Quibloom', 'Quib')
        expected = {}
        # Offers that have not drawn, a next egg, a draw fixed before a failed
        # payment, and a quib already made all need exactly the same old version.
        for i, (status, drawn) in enumerate((('offered', False), ('next', False), ('offered', True),
                                             ('making', True), ('playing', True))):
            secret = f'{i:064x}'
            fields = {'secret': secret, 'commitment': draw.commitment(secret), 'status': status}
            if drawn:
                asset = f'PRACTICE#QUIB-{fields["commitment"][:8].upper()}'
                rarity, traits = draw.draw(secret, 'old word', asset, [55, 25, 13, 6, 1], version=1)
                fields.update(asset=asset, rarity=rarity, traits=traits, word='old word',
                              looks_key=draw.looks_key(traits, version=1))
            row = Old.objects.create(garden_id=garden.pk, keeper_id=keepers[i].pk, **fields)
            expected[row.pk] = fields

        apps = self._migrate(self.after)
        New = apps.get_model('Quibloom', 'Quib')
        for row in New.objects.filter(pk__in=expected):
            self.assertEqual((row.catalogue_version, row.draw_block), (1, {}))
            for field, value in expected[row.pk].items():
                self.assertEqual(getattr(row, field), value)

        secret = f'{5:064x}'
        newly_offered = New.objects.create(garden_id=garden.pk, keeper_id=keepers[-1].pk,
                                           secret=secret, commitment=draw.commitment(secret))
        self.assertEqual(newly_offered.catalogue_version, 2)
