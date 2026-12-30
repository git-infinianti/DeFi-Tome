from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from API.rpc_procedure_registry import is_allowed_rpc_procedure
from User.models import PasswordCheckState
from User.password_check import MAX_FAILED_ATTEMPTS, RECENT_SECONDS
from Wallet.models import UserWallet
from Wallet.wallet import Wallet


PASSWORD = 'correct horse 42'
ENTROPY = '00' * 16
SEND = {'currency': 'EVR', 'recipient_address': 'ERecipient', 'amount': '1.5'}


class PasswordCheckTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('holder', password=PASSWORD)
        # An account from before the EVR for new accounts, so its recovery words are not locked.
        self.user.welcome_gift.delete()
        self.wallet = UserWallet.objects.create(user=self.user, name='Mine', entropy=ENTROPY)
        self.client.force_login(self.user)
        self.phrase_start = f'<span class="word">{Wallet(ENTROPY).get_mnemonic().split()[0]}</span>'

    def backup(self, password=None):
        data = {} if password is None else {'confirm_password': password}
        return self.client.post(reverse('backup_wallet'), data)

    def test_recovery_phrase_needs_the_password_every_time(self):
        page = self.client.get(reverse('backup_wallet'))
        self.assertContains(page, 'confirm_password')
        self.assertNotContains(page, self.phrase_start)
        self.assertNotContains(self.backup(), self.phrase_start)
        self.assertNotContains(self.backup('wrong'), self.phrase_start, status_code=403)

        shown = self.backup(PASSWORD)
        self.assertContains(shown, self.phrase_start)
        self.assertIn('no-store', shown['Cache-Control'])

        # A recent confirmation is not enough for the phrase.
        self.assertNotContains(self.client.get(reverse('backup_wallet')), self.phrase_start)
        self.assertNotContains(self.backup(), self.phrase_start)

    @patch('Wallet.views.create_and_send_evr_transaction')
    def test_send_without_the_password_sends_nothing_and_keeps_the_form(self, mock_send):
        self.backup(PASSWORD)
        for extra in ({}, {'confirm_password': 'wrong'}):
            response = self.client.post(reverse('send_funds'), {**SEND, **extra})
            self.assertIn('Send 1.5 EVR to ERecipient', response.content.decode())
            self.assertIn('name="amount" value="1.5"', response.content.decode())
            self.assertNotIn('value="wrong"', response.content.decode())
        mock_send.assert_not_called()

    def test_wallet_profile_changes_do_not_ask(self):
        response = self.client.post(reverse('send_funds'), {'action': 'create_profile', 'profile_name': ''})
        self.assertEqual(response.status_code, 302)

    def test_repeated_wrong_passwords_lock_the_check(self):
        for _attempt in range(MAX_FAILED_ATTEMPTS - 1):
            self.assertEqual(self.backup('wrong').status_code, 403)
        self.assertEqual(self.backup('wrong').status_code, 429)
        self.assertEqual(self.backup(PASSWORD).status_code, 429)

        PasswordCheckState.objects.update(locked_until=timezone.now() - timedelta(seconds=1))
        self.assertContains(self.backup(PASSWORD), self.phrase_start)
        self.assertEqual(PasswordCheckState.objects.get().failed_attempts, 0)

    def test_trading_asks_again_once_the_confirmation_is_old(self):
        order = {'pair_id': '', 'side': 'buy', 'price': '1', 'quantity': '1'}
        url = reverse('place_limit_order')
        self.assertContains(self.client.post(url, order), 'confirm_password')
        self.assertEqual(self.client.post(url, {**order, 'confirm_password': PASSWORD}).status_code, 302)
        self.assertEqual(self.client.post(url, order).status_code, 302)

        session = self.client.session
        session['password_confirmed_at'] -= RECENT_SECONDS
        session.save()
        self.assertContains(self.client.post(url, order), 'confirm_password')

    def test_api_cannot_sign_with_keys_held_by_the_node(self):
        for procedure in ('signrawtransaction', 'signmessagewithprivkey', 'signmessage', 'sendtoaddress', 'dumpprivkey'):
            self.assertFalse(is_allowed_rpc_procedure(procedure))

    def test_form_with_a_file_is_not_sent_on_without_it(self):
        response = self.client.post(reverse('create_listing'), {
            'action': 'mint_unique_asset', 'mint_image_file': SimpleUploadedFile('a.png', b'x'),
        })
        self.assertContains(response, 'Back button')
        self.assertNotContains(response, 'mint_unique_asset')

    def test_every_spending_page_asks(self):
        self.user.is_staff = True
        self.user.save()
        for url in (
            reverse('accept_swap_offer', args=[1]),
            reverse('create_listing'),
            reverse('place_limit_order'),
            reverse('place_market_order'),
            reverse('place_stop_loss_order'),
            reverse('asset_creation_wizard'),
            reverse('messaging_channel_management'),
            reverse('address_metadata_tag_create'),
            reverse('create_api_key'),
            reverse('dec_poker_admin'),
            reverse('dec_poker_instance', args=[1]),
            reverse('replace_wallet'),
            reverse('send_funds'),
        ):
            with self.subTest(url=url):
                self.assertTemplateUsed(self.client.post(url), 'site/confirm_password.html')
