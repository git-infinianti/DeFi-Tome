import re

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse

from User.models import TwoStepSignIn
from User.password_check import MAX_FAILED_ATTEMPTS
from User.tests_two_step import PASSWORD, TwoStepTestCase
from User.two_step import STEP_SECONDS, app_code


@override_settings(STAFF_TWO_STEP_REQUIRED=True)
class StaffTwoStepTests(TwoStepTestCase):
    """Staff must use two-step sign-in before they reach anything but its setup."""

    def setUp(self):
        super().setUp()
        User.objects.filter(pk=self.user.pk).update(is_staff=True, is_superuser=True)
        self.user.refresh_from_db()
        self.gate = reverse('two_step_staff')

    def gate_to(self, next_url):
        return f'{self.gate}?next={next_url}'

    def shown_secret(self, client=None):
        page = (client or self.client).get(reverse('two_step_setup')).content.decode()
        return re.search(r'<code[^>]*>([A-Z2-7 ]+)</code>', page)[1].replace(' ', '')

    def test_password_alone_reaches_only_the_setup_page(self):
        self.assertRedirects(self.enter_password(next='/admin/'), self.gate_to('/admin/'), fetch_redirect_response=False)
        self.assertSignedIn()
        for url in ('/admin/', reverse('settings'), reverse('home')):
            self.assertRedirects(self.client.get(url), self.gate_to(url), fetch_redirect_response=False)
        self.assertContains(self.client.get(self.gate), 'Set up two-step sign-in')

    def test_setting_it_up_opens_the_staff_pages(self):
        self.enter_password(next='/admin/')
        response = self.client.post(reverse('two_step_start'), {'confirm_password': PASSWORD})
        self.assertRedirects(response, reverse('two_step_setup'))
        code = app_code(self.shown_secret(), self.now // STEP_SECONDS)
        self.assertContains(self.client.post(reverse('two_step_setup'), {'code': code}), 'backup')
        self.assertEqual(self.client.get('/admin/').status_code, 200)

    def test_signing_in_with_a_code_opens_the_staff_pages(self):
        self.turn_on()
        self.assertRedirects(self.enter_password(), reverse('two_step_code'))
        self.enter_code(self.code())
        self.assertEqual(self.client.get('/admin/').status_code, 200)

    def test_session_opened_without_a_code_must_enter_one(self):
        # Such as a session that was open before the rule, or an account set up meanwhile in another browser.
        self.turn_on()
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get('/admin/'), self.gate_to('/admin/'), fetch_redirect_response=False)
        page = self.client.get(self.gate)
        self.assertContains(page, 'Enter your code')
        self.assertNotContains(page, 'Set up now')

        wrong = self.client.post(self.gate, {'code': '000000', 'next': '/admin/'})
        self.assertContains(wrong, 'That code is not right', status_code=403)
        self.assertRedirects(
            self.client.post(self.gate, {'code': self.code(), 'next': '/admin/'}), '/admin/',
        )
        self.assertEqual(self.client.get('/admin/').status_code, 200)

    def test_backup_code_works_on_the_staff_page(self):
        self.turn_on()
        self.client.force_login(self.user)
        self.client.post(self.gate, {'code': self.codes[0], 'backup': '1'})
        self.assertEqual(self.client.get('/admin/').status_code, 200)

    def test_staff_page_locks_after_repeated_wrong_codes(self):
        self.turn_on()
        self.client.force_login(self.user)
        for _ in range(MAX_FAILED_ATTEMPTS):
            response = self.client.post(self.gate, {'code': '000000'})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(self.client.post(self.gate, {'code': self.code()}).status_code, 429)

    def test_passing_another_accounts_code_does_not_count(self):
        other = User.objects.create_user('other', password=PASSWORD)
        self.turn_on(other)
        client = Client()
        self.enter_password(client, username='other')
        self.enter_code(self.code(), client)
        session = client.session
        # The mark belongs to the account that passed the code.
        session['_auth_user_id'] = str(self.user.pk)
        session['_auth_user_hash'] = self.user.get_session_auth_hash()
        session.save()
        self.assertRedirects(client.get('/admin/'), self.gate_to('/admin/'), fetch_redirect_response=False)

    def test_next_goes_only_to_this_site(self):
        self.turn_on()
        self.client.force_login(self.user)
        response = self.client.post(self.gate, {'code': self.code(), 'next': 'https://evil.example/'})
        self.assertRedirects(response, reverse('home'), fetch_redirect_response=False)

    def test_json_requests_get_a_plain_refusal(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('settings'), HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertIn('two-step', response.json()['error'])

    def test_signing_out_still_works(self):
        self.client.force_login(self.user)
        self.client.post(reverse('logout'))
        self.assertSignedIn(False)

    def test_people_who_are_not_staff_are_not_asked(self):
        plain = User.objects.create_user('plain', password=PASSWORD)
        client = Client()
        client.force_login(plain)
        self.assertEqual(client.get(reverse('settings')).status_code, 200)

    def test_admin_sign_in_sends_staff_without_it_to_the_main_site(self):
        response = self.client.post(reverse('admin:login'), {'username': 'holder', 'password': PASSWORD})
        self.assertContains(response, 'Staff accounts must use two-step sign-in')
        self.assertContains(response, 'href="/user/login/?next=/admin/"')
        self.assertSignedIn(False)

    def test_staff_cannot_turn_it_off(self):
        self.turn_on()
        self.enter_password()
        self.enter_code(self.code())
        self.assertNotContains(self.client.get(reverse('settings')), 'Turn off two-step sign-in')
        response = self.client.post(
            reverse('two_step_turn_off'), {'confirm_password': PASSWORD, 'confirm_code': self.codes[0]}, follow=True,
        )
        self.assertContains(response, 'Staff accounts must keep two-step sign-in on')
        self.assertTrue(TwoStepSignIn.objects.filter(user=self.user).exists())

    @override_settings(STAFF_TWO_STEP_REQUIRED=False)
    def test_can_be_turned_off_for_the_site(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/admin/').status_code, 200)
        self.assertRedirects(self.client.get(self.gate), reverse('home'), fetch_redirect_response=False)


@override_settings(SIGN_IN_FAILURES_PER_ADDRESS=3)
class CodeAddressLimitTests(TwoStepTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def test_wrong_codes_count_against_the_address(self):
        self.turn_on()
        other = User.objects.create_user('other', password=PASSWORD)
        self.turn_on(other)
        other_secret = self.two_step.secret
        waiting = Client()
        self.enter_password(waiting, username='other')

        # A few wrong codes on two accounts, fewer than either account's own limit.
        for username in ('holder', 'other', 'holder'):
            client = Client()
            self.enter_password(client, username=username)
            self.enter_code('000000', client)

        self.assertEqual(self.enter_password(Client()).status_code, 429)
        response = self.enter_code(app_code(other_secret, self.now // STEP_SECONDS), waiting)
        self.assertContains(response, 'from your network', status_code=429)
        self.assertSignedIn(False, waiting)
