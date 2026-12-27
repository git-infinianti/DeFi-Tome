"""Tests for the shared site layout, public pages and display filters."""
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from User.templatetags.site_tags import amount, unix_time


class PublicPageTests(TestCase):
    def test_visitors_see_the_welcome_page_instead_of_a_login_form(self):
        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'site/landing.html')
        self.assertContains(response, reverse('register'))
        self.assertContains(response, reverse('learn'))

    def test_signed_in_people_see_their_dashboard(self):
        self.client.force_login(User.objects.create_user('reader', password='pass'))

        response = self.client.get(reverse('home'))

        self.assertTemplateNotUsed(response, 'site/landing.html')
        self.assertTemplateUsed(response, 'home/index.html')

    def test_guide_is_public(self):
        response = self.client.get(reverse('learn'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Testnet')


class SampleDataNoticeTests(TestCase):
    def test_made_up_block_is_labelled_and_shows_its_details(self):
        with patch('Explorer.views._rpc_call', side_effect=Exception('offline')):
            response = self.client.get(reverse('block_detail', args=[321]))

        self.assertContains(response, 'Sample data.')
        self.assertContains(response, '<h1>Block #321</h1>', html=True)

    def test_made_up_transaction_is_labelled(self):
        with patch('Explorer.views._rpc_call', side_effect=Exception('offline')):
            response = self.client.get(reverse('transaction_detail', args=['a' * 64]))

        self.assertContains(response, 'Sample data.')


class DisplayFilterTests(SimpleTestCase):
    def test_amount_trims_zeros_and_groups_thousands(self):
        self.assertEqual(amount(Decimal('30000.00000000')), '30,000')
        self.assertEqual(amount(Decimal('0.01500000')), '0.015')
        self.assertEqual(amount(Decimal('0E-8')), '0')

    def test_unix_time_handles_missing_values(self):
        self.assertEqual(unix_time(0).year, 1970)
        self.assertFalse(unix_time(None))


class MintFormTests(TestCase):
    def test_mint_form_offers_every_optional_detail(self):
        user = User.objects.create_user('maker', password='pass')
        self.client.force_login(user)

        with patch(
            'Listings.views._get_user_asset_balances',
            return_value=({'GALLERY!': Decimal('1')}, None),
        ):
            response = self.client.get(reverse('create_listing'))

        fields = response.context['mint_detail_fields']
        self.assertTrue(fields)
        for field in fields:
            self.assertContains(response, f'name="mint_meta_{field["key"]}"')
        self.assertContains(response, 'name="mint_icon_file"')
