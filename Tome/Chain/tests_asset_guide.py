"""The guide to Evrmore's kinds of assets, and that every game says in its metadata what its assets are for."""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from Media.asset_metadata import build_asset_metadata, read_asset_metadata

from . import asset_guide
from .chain import ISSUE_COSTS

TOME = Path(settings.BASE_DIR)
# Apps whose assets show Evrmore in the quib games, with the clubs whose badges guilds use, and the issuer itself.
GAME_APPS = ('Quibloom', 'Frontier', 'Exchange', 'Lucky', 'Clubs', 'Chain')


def _sources():
    for app in GAME_APPS:
        for path in sorted((TOME / app).rglob('*.py')):
            if 'test' in path.name or 'migrations' in path.parts or path.name == 'asset_guide.py':
                continue
            yield path, path.read_text()


class GuideTests(SimpleTestCase):
    def test_every_kind_that_evrmore_issues_is_in_the_guide(self):
        issued = {'reissue' if kind == 'reissue_restricted' else kind for kind in ISSUE_COSTS}
        self.assertLessEqual(issued, set(asset_guide.BY_KEY))

    def test_every_kind_says_what_it_is_for_and_where_the_games_use_it(self):
        for kind in asset_guide.KINDS:
            self.assertTrue(kind.made_for and kind.costs and kind.looks_like, kind.key)
            self.assertTrue(kind.uses, f'{kind.key} has no use in the quib games')
            for game, use in kind.uses:
                self.assertIn(game, (asset_guide.QUIBLOOM, asset_guide.FRONTIER))
                self.assertTrue(use.endswith('.'), use)

    def test_finish_adds_what_the_asset_is_for(self):
        metadata = build_asset_metadata('ROOT/SPARK', {'name': 'Spark', 'description': 'A coin.', 'keywords': 'quibloom, coin'})
        done = asset_guide.finish({**metadata, 'practice': {'supply': '5'}}, 'sub', 'Players earn it.', game='Quibloom', proof='In practice.')
        self.assertEqual(read_asset_metadata(done, 'ROOT/SPARK').problems, ())
        self.assertEqual(done['practice'], {'supply': '5'})
        self.assertEqual(done['type'], 'Tokens')
        self.assertEqual(done['issuer'], f'Quibloom on {asset_guide.site_name()}')
        self.assertEqual(done['keywords'], 'quibloom, coin, evrmore, sub asset')
        self.assertEqual(done[asset_guide.BLOCK], {
            'type': 'Sub asset', 'made_for': asset_guide.BY_KEY['sub'].made_for, 'used_here_for': 'Players earn it.', 'game': 'Quibloom',
            'spec': asset_guide.SPEC, 'proof': 'In practice.',
        })
        self.assertEqual(asset_guide.finish(done, 'sub', 'Players earn it.', game='Quibloom', proof='In practice.'), done)

    def test_strict_for_new_assets_and_lenient_for_those_on_the_network(self):
        with self.assertRaisesMessage(ValueError, 'needs a name'):
            asset_guide.finish({'symbol': 'ROOT/X', 'description': 'X'}, 'sub', 'Used.', game='G')
        self.assertEqual(asset_guide.finish({'symbol': 'ROOT/X', 'name': 'X'}, 'sub', 'Used.', game='G')['description'], 'Used.')
        with self.assertRaisesMessage(ValueError, 'used for'):
            asset_guide.finish({'name': 'X', 'description': 'Y'}, 'sub', ' ', game='G')
        with self.assertRaisesMessage(ValueError, 'not a kind of asset'):
            asset_guide.finish({'name': 'X', 'description': 'Y'}, 'burn', 'Used.', game='G')
        old = asset_guide.finish({'symbol': 'ROOT/X', 'icon': 'not a picture'}, 'sub', 'Used.', game='G', strict=False)
        self.assertNotIn('icon', old)
        self.assertEqual(old['symbol'], 'ROOT/X')

    def test_every_game_finishes_the_metadata_of_what_it_makes(self):
        for path, source in _sources():
            with self.subTest(path.relative_to(TOME)):
                if 'build_asset_metadata(' in source:
                    self.assertIn('asset_guide.finish(', source, 'builds metadata without saying what the asset is for')
                if re.search(r'\.issue_asset\(', source):
                    self.assertTrue(
                        re.search(r'asset_guide\.finish\(|publish_metadata\(|\._publish\(', source),
                        'issues an asset whose metadata is not made by a finished publisher',
                    )
