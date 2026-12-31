"""The pages for several sites guarding a town."""
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from Casino.models import SharedGame
from Frontier import guards
from Frontier.models import Guard, Keeping, Land
from Practice.chain import PracticeError
from Quibloom.test_coin import APPLES
from Wallet.models import WalletAddress

from .test_open import MIXED
from .test_pages import PageCase

A, B, C = 'ab12cd34' * 8, 'b' * 64, 'c' * 64


@override_settings(EVRLIGHT_RELAYS=['http://127.0.0.1:1/relay/'])
class GuardingPages(PageCase):
    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)
        self.enterContext(patch('Frontier.guards.work_soon'))
        self.client.force_login(self.staff)

    def offers(self, **more):
        return [Guard.objects.create(land=self.land, site=site, key='02' + site[:1] * 64, number=5, **more) for site in (A, B)]

    def test_only_admins(self):
        self.client.force_login(self.anna)
        with patch('Frontier.guards.share') as share, patch('Frontier.guards.offer') as offer:
            self.post('frontier_share', self.land.pk, guard=['1', '2'])
            self.post('frontier_guard', game='1')
            self.post('frontier_guard_again', 1)
        self.assertFalse(share.called or offer.called)

    def test_choosing_guards(self):
        self.assertContains(self.get('frontier_manage_land', self.land.pk), 'No site has offered')
        one, two = self.offers()
        page = self.get('frontier_manage_land', self.land.pk)
        self.assertContains(page, 'Site ab12 cd34')
        self.assertContains(page, 'taken back')
        with patch('Frontier.guards.share', side_effect=PracticeError('Not today.')) as share:
            self.assertContains(self.post('frontier_share', self.land.pk, guard=[one.pk, two.pk], password=''), 'password')
            self.assertFalse(share.called)
            self.assertContains(self.post('frontier_share', self.land.pk, guard=[one.pk, two.pk, 'x']), 'Not today.')
        self.assertEqual(share.call_args.args[2], [one.pk, two.pk])

    def test_a_site_that_found_a_problem_can_not_be_chosen(self):
        self.offers(problem='Deed 4: something')
        self.assertContains(self.get('frontier_manage_land', self.land.pk), 'At least 2 sites have to be ready')

    def test_a_guarded_town(self):
        keys = ['02' + letter * 64 for letter in 'def']
        self.offers(status=Guard.ACTIVE)
        Land.objects.filter(pk=self.land.pk).update(pot_script=guards.script_for(keys))
        self.assertContains(self.get('frontier_manage_land', self.land.pk), '2 of them have to sign')
        self.assertContains(self.get('frontier_how', self.land.pk), 'is guarded by 3 sites')
        self.assertContains(self.get('frontier_record', self.land.pk), '2 of 3 sites have to sign')

    def test_towns_of_others(self):
        town = SharedGame.objects.create(
            site=A, network_mode='testnet', kind=SharedGame.FRONTIER, number=3, title='Far Haven', coin=APPLES, coin_name='Apples', seen_at=timezone.now())
        self.assertContains(self.get('frontier_manage'), 'Offer to guard Far Haven')
        with patch('Frontier.guards.offer', side_effect=PracticeError('It is off.')) as offer:
            self.assertContains(self.post('frontier_guard', game=town.pk), 'It is off.')
        self.assertEqual(offer.call_args.args, ('testnet', A, 3))
        self.assertEqual(self.client.post('/arcade/frontier/manage/guard/', {'game': 'x'}).status_code, 404)
        kept = Keeping.objects.create(
            network_mode='testnet', site=A, town=3, title='Far Haven', key=WalletAddress.objects.first(), public_key='02', number=9, problem='Deed 10: no')
        page = self.get('frontier_manage')
        self.assertNotContains(page, 'Offer to guard Far Haven')
        self.assertContains(page, 'signs nothing for it: Deed 10: no')
        self.post('frontier_guard_again', kept.pk)
        kept.refresh_from_db()
        self.assertEqual(kept.problem, '')

    def test_a_town_that_is_older_than_its_record(self):
        self.land.deeds.all().delete()
        page = self.client.get(f'/arcade/frontier/{self.land.pk}/record/')
        self.assertContains(page, 'older than its record')
        self.assertNotContains(page, 'Download the record')
