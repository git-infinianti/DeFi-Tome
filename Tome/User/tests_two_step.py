import re
import time
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from User.models import BackupCode, EvrmoreAuthenticationAddress, SocialAccount, TwoStepSignIn
from User.password_check import MAX_FAILED_ATTEMPTS
from User.tests_social_auth import SocialAuthTestCase
from User.two_step import (
    PENDING_SECONDS, STEP_SECONDS, app_code, matching_step, new_secret, replace_backup_codes,
)


PASSWORD = 'correct horse 42'


class TwoStepTestCase(TestCase):
    def setUp(self):
        # Hold the clock still in the middle of a step, so no test straddles two.
        self.now = 1_900_000_000 // STEP_SECONDS * STEP_SECONDS + 15
        clock = patch('User.two_step.time.time', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.user = User.objects.create_user('holder', password=PASSWORD)

    def turn_on(self, user=None):
        self.two_step = TwoStepSignIn.objects.create(user=user or self.user, secret=new_secret())
        self.codes = replace_backup_codes(self.two_step)

    def code(self, offset=0):
        return app_code(self.two_step.secret, self.now // STEP_SECONDS + offset)

    def enter_password(self, client=None, **extra):
        return (client or self.client).post(
            reverse('login'), {'username': 'holder', 'password': PASSWORD, **extra},
        )

    def enter_code(self, code, client=None):
        return (client or self.client).post(reverse('two_step_code'), {'code': code})

    def assertSignedIn(self, signed_in=True, client=None):
        self.assertEqual('_auth_user_id' in (client or self.client).session, signed_in)


class CodeTests(TestCase):
    def test_matches_the_published_test_values(self):
        # RFC 6238, appendix B, cut to 6 digits. The secret is '12345678901234567890'.
        secret = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
        for moment, code in ((59, '287082'), (1111111109, '081804'), (20000000000, '353130')):
            with patch('User.two_step.time.time', return_value=moment):
                self.assertEqual(matching_step(secret, code), moment // STEP_SECONDS)


class SignInTests(TwoStepTestCase):
    def setUp(self):
        super().setUp()
        self.turn_on()

    def test_password_alone_does_not_sign_in(self):
        response = self.enter_password(next='/learn/')
        self.assertRedirects(response, reverse('two_step_code'))
        self.assertSignedIn(False)
        self.assertEqual(self.client.get(reverse('settings')).status_code, 302)

        self.assertRedirects(self.enter_code(self.code()), '/learn/')
        self.assertSignedIn()

    def test_code_page_needs_the_password_first(self):
        self.assertRedirects(self.enter_code(self.code()), reverse('login'))
        self.assertSignedIn(False)

    def test_accepts_spaces_and_a_clock_slightly_off_only(self):
        for offset, works in ((-2, False), (2, False), (-1, True), (1, True)):
            client = Client()
            self.enter_password(client)
            code = self.code(offset)
            self.enter_code(f'{code[:3]} {code[3:]}', client)
            self.assertSignedIn(works, client)

    def test_app_code_works_once(self):
        self.enter_password()
        self.enter_code(self.code())
        other = Client()
        self.enter_password(other)
        self.assertContains(self.enter_code(self.code(), other), 'already used', status_code=403)
        self.assertSignedIn(False, other)

    def test_backup_code_works_once(self):
        for works in (True, False):
            client = Client()
            self.enter_password(client)
            self.enter_code(self.codes[0].upper(), client)
            self.assertSignedIn(works, client)
        self.assertEqual(self.two_step.backup_codes.count(), len(self.codes) - 1)

    def test_backup_code_of_another_account_is_refused(self):
        self.turn_on(User.objects.create_user('other', password=PASSWORD))
        self.enter_password()
        self.enter_code(self.codes[0])
        self.assertSignedIn(False)

    def test_odd_input_is_just_wrong(self):
        self.enter_password()
        for code in ('', '１２３４５６', 'é' * 12):
            self.assertEqual(self.enter_code(code).status_code, 403)

    def test_locks_after_repeated_wrong_codes_from_any_browser(self):
        self.enter_password()
        for _ in range(MAX_FAILED_ATTEMPTS):
            response = self.enter_code('nope')
        self.assertContains(response, 'Too many wrong codes', status_code=429)
        other = Client()
        self.enter_password(other)
        for code in (self.code(), self.codes[0]):
            self.assertEqual(self.enter_code(code, other).status_code, 429)
        self.assertEqual(self.two_step.backup_codes.count(), len(self.codes))

        TwoStepSignIn.objects.update(locked_until=timezone.now() - timedelta(seconds=1))
        self.enter_code(self.code(), other)
        self.assertSignedIn(client=other)

    def test_waiting_too_long_starts_over(self):
        self.enter_password()
        self.now += PENDING_SECONDS
        self.assertRedirects(self.enter_code(self.code()), reverse('login'))
        self.assertSignedIn(False)

    def test_deactivated_account_cannot_finish(self):
        self.enter_password()
        User.objects.update(is_active=False)
        self.enter_code(self.code())
        self.assertSignedIn(False)

    def test_wallet_sign_in_asks_for_the_code(self):
        address = 'EL5MFdaF8msRaUEDu9mxSNniPSswNmNRgq'
        EvrmoreAuthenticationAddress.objects.create(user=self.user, address=address)
        session = self.client.session
        session['evrmore_wallet_login_address'] = address
        session['evrmore_wallet_login_challenge'] = 'challenge'
        session.save()
        with patch('User.backends.verify_evrmore_signature', return_value=True):
            response = self.client.post(reverse('wallet_login'), {
                'action': 'verify', 'address': address, 'challenge': 'challenge', 'signature': 'signed',
            })
        self.assertRedirects(response, reverse('two_step_code'))
        self.assertSignedIn(False)
        self.enter_code(self.code())
        self.assertSignedIn()

    def test_admin_page_sends_the_account_to_the_main_sign_in(self):
        User.objects.update(is_staff=True, is_superuser=True)
        data = {'username': 'holder', 'password': PASSWORD}
        response = self.client.post(reverse('admin:login'), data)
        self.assertContains(response, 'href="/user/login/?next=/admin/"')
        self.assertSignedIn(False)

        TwoStepSignIn.objects.all().delete()
        self.client.post(reverse('admin:login'), data)
        self.assertSignedIn()


class SocialSignInTests(SocialAuthTestCase):
    def test_google_and_discord_ask_for_the_code(self):
        user = User.objects.create_user('holder', password=PASSWORD)
        two_step = TwoStepSignIn.objects.create(user=user, secret=new_secret())
        for provider, uid in (('google', '1001'), ('discord', '2002')):
            SocialAccount.objects.create(user=user, provider=provider, uid=uid)
            self.assertRedirects(self.finish(provider), reverse('two_step_code'))
            self.assertNotIn('_auth_user_id', self.client.session)
        self.client.post(
            reverse('two_step_code'), {'code': app_code(two_step.secret, int(time.time()) // STEP_SECONDS)},
        )
        self.assertIn('_auth_user_id', self.client.session)


class ManageTests(TwoStepTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def post(self, name, password=PASSWORD):
        return self.client.post(reverse(name), {'confirm_password': password} if password else {})

    def shown_secret(self):
        page = self.client.get(reverse('two_step_setup')).content.decode()
        return re.search(r'<code[^>]*>([A-Z2-7 ]+)</code>', page)[1].replace(' ', '')

    def test_set_up_and_sign_in(self):
        self.assertContains(self.client.get(reverse('settings')), 'Set up two-step sign-in')
        self.assertRedirects(self.post('two_step_start'), reverse('two_step_setup'))
        secret = self.shown_secret()

        wrong = self.client.post(reverse('two_step_setup'), {'code': '000'})
        self.assertContains(wrong, 'That code is not right', status_code=400)
        self.assertContains(wrong, 'issuer=DeFi%20Tome', status_code=400)
        self.assertFalse(TwoStepSignIn.objects.exists())
        self.assertEqual(self.shown_secret(), secret)

        code = app_code(secret, self.now // STEP_SECONDS)
        page = self.client.post(reverse('two_step_setup'), {'code': code})
        backup_codes = re.findall(r'<li>([a-z2-9-]{14})</li>', page.content.decode())
        self.assertEqual(len(backup_codes), 10)
        self.assertContains(self.client.get(reverse('settings')), '10 backup codes left')

        # The code that turned it on is used up.
        client = Client()
        self.enter_password(client)
        self.assertEqual(self.enter_code(code, client).status_code, 403)
        self.enter_code(backup_codes[0], client)
        self.assertSignedIn(client=client)

    def test_every_change_needs_the_password_and_a_code_even_if_entered_recently(self):
        self.post('two_step_start')
        secret = self.shown_secret()
        self.client.post(reverse('two_step_setup'), {'code': app_code(secret, self.now // STEP_SECONDS)})
        before = set(BackupCode.objects.values_list('digest', flat=True))
        for name in ('two_step_turn_off', 'two_step_backup_codes'):
            self.assertContains(self.post(name, password=''), "Confirm it's you")
            self.assertEqual(self.post(name, password='wrong').status_code, 403)
            # The password alone is no longer enough.
            self.assertContains(self.post(name), 'a code from your authenticator app')
        self.assertEqual(set(BackupCode.objects.values_list('digest', flat=True)), before)

        page = self.client.post(reverse('two_step_backup_codes'), {
            'confirm_password': PASSWORD, 'confirm_code': app_code(secret, self.now // STEP_SECONDS + 1),
        })
        self.assertContains(page, 'old backup codes no longer work')
        after = set(BackupCode.objects.values_list('digest', flat=True))
        self.assertEqual((len(after), before & after), (10, set()))

        # A backup code works in place of the app, for someone who lost their phone.
        backup_code = re.findall(r'<li>([a-z2-9-]{14})</li>', page.content.decode())[0]
        self.client.post(reverse('two_step_turn_off'), {'confirm_password': PASSWORD, 'confirm_code': backup_code})
        self.assertFalse(TwoStepSignIn.objects.exists() or BackupCode.objects.exists())

    def test_setup_page_needs_the_password_step(self):
        self.assertContains(self.post('two_step_start', password=''), "Confirm it's you")
        self.assertRedirects(self.client.get(reverse('two_step_setup')), reverse('settings'))

    def test_setup_cannot_replace_an_app_that_is_already_on(self):
        self.post('two_step_start')
        self.turn_on()
        self.assertRedirects(self.client.get(reverse('two_step_setup')), reverse('settings'))
        self.post('two_step_start')
        self.assertEqual(TwoStepSignIn.objects.get().secret, self.two_step.secret)


class OperatorTests(TwoStepTestCase):
    def test_operator_can_turn_it_off(self):
        self.turn_on()
        call_command('turn_off_two_step', 'holder', stdout=StringIO())
        self.enter_password()
        self.assertSignedIn()
        with self.assertRaises(CommandError):
            call_command('turn_off_two_step', 'holder')

    def test_secret_is_encrypted_and_survives_key_rotation(self):
        self.turn_on()
        with connection.cursor() as cursor:
            cursor.execute('SELECT secret FROM User_twostepsignin')
            self.assertTrue(cursor.fetchone()[0].startswith('enc:v1:'))

        new, old = Fernet.generate_key().decode(), Fernet.generate_key().decode()
        with override_settings(WALLET_ENCRYPTION_KEYS=[old]):
            TwoStepSignIn.objects.update(secret=self.two_step.secret)
        with override_settings(WALLET_ENCRYPTION_KEYS=[new, old]):
            call_command('rotate_wallet_encryption', stdout=StringIO())
        with override_settings(WALLET_ENCRYPTION_KEYS=[new]):
            self.assertEqual(TwoStepSignIn.objects.get().secret, self.two_step.secret)
