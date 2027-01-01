"""Accounts with two-step sign-in enter a code wherever they enter their password to spend or reveal something."""

from django.contrib.auth.models import User
from django.http import HttpResponse
from django.template import Context, Template
from django.test import override_settings
from django.urls import include, path, reverse

from API.models import APIKey
from Companion.models import DiscordLinkCode
from User.password_check import MAX_FAILED_ATTEMPTS, password_required
from User.tests_two_step import PASSWORD, TwoStepTestCase
from User.two_step import STEP_SECONDS, app_code


ran = []


def _record(name):
    def view(request):
        ran.append(name)
        return HttpResponse(f'{name} done')
    return view


urlpatterns = [
    path('test-send/', password_required('send this payment')(_record('send')), name='test_send'),
    path('test-trade/', password_required('trade', recent_ok=True)(_record('trade')), name='test_trade'),
    path('test-link/', password_required('link it', ask_password=False)(_record('link')), name='test_link'),
    path('', include('Tome.urls')),
]


@override_settings(ROOT_URLCONF='User.tests_confirm_code')
class ConfirmCodeTests(TwoStepTestCase):
    def setUp(self):
        super().setUp()
        ran.clear()
        self.client.force_login(self.user)

    def post(self, name, password=PASSWORD, code=None, **fields):
        data = dict(fields)
        if password:
            data['confirm_password'] = password
        if code:
            data['confirm_code'] = code
        return self.client.post(reverse(name), data)

    def test_accounts_without_two_step_need_only_the_password(self):
        self.assertContains(self.post('test_send'), 'send done')
        self.assertContains(self.post('test_link', password=''), 'link done')

    def test_sending_needs_a_code_too(self):
        self.turn_on()
        prompt = self.post('test_send', amount='5')
        self.assertContains(prompt, 'password and a code from your authenticator app')
        self.assertContains(prompt, 'name="confirm_code"')
        self.assertContains(prompt, 'name="amount" value="5"')
        self.assertEqual(ran, [])

        self.assertContains(self.post('test_send', code='000000'), 'That code is not right', status_code=403)
        self.assertContains(self.post('test_send', code=self.code()), 'send done')

        # Every send takes a new code: this one is used up.
        self.assertEqual(self.post('test_send', code=self.code()).status_code, 403)
        self.assertContains(self.post('test_send', code=self.codes[0]), 'send done')
        self.assertEqual(ran, ['send', 'send'])

    def test_a_wrong_password_does_not_use_up_the_code(self):
        self.turn_on()
        self.assertContains(self.post('test_send', password='wrong', code=self.code()), 'password is not right', status_code=403)
        self.assertContains(self.post('test_send', code=self.code()), 'send done')

    def test_wrong_codes_lock_the_check(self):
        self.turn_on()
        for _ in range(MAX_FAILED_ATTEMPTS):
            response = self.post('test_send', code='000000')
        self.assertContains(response, 'Too many wrong codes', status_code=429)
        self.assertEqual(self.post('test_send', code=self.code()).status_code, 429)
        self.assertEqual(ran, [])

    def test_a_recent_password_and_code_last_15_minutes(self):
        self.turn_on()
        self.post('test_trade', code=self.code())
        self.assertContains(self.post('test_trade', password=''), 'trade done')
        # Sending still asks every time.
        self.assertContains(self.post('test_send', password=''), 'Confirm it')

    def test_a_recent_password_without_a_code_is_not_enough(self):
        # Such as a password entered before two-step sign-in was turned on.
        self.post('test_trade')
        self.turn_on()
        self.assertContains(self.post('test_trade', password=''), 'name="confirm_code"')
        self.assertEqual(ran, ['trade'])

    def test_code_only_checks_ask_for_no_password(self):
        self.turn_on()
        prompt = self.post('test_link', password='')
        self.assertContains(prompt, 'Enter a code from your authenticator app to link it')
        self.assertNotContains(prompt, 'name="confirm_password"')
        self.assertContains(self.post('test_link', password='', code=self.code()), 'link done')

    def test_forms_that_ask_for_the_password_also_ask_for_the_code(self):
        field = Template('{% include "site/password_field.html" %}')
        self.assertNotIn('confirm_code', field.render(Context({'user': self.user})))
        self.turn_on()
        self.assertIn('name="confirm_code"', field.render(Context({'user': self.user})))


class KeyAndBotTests(TwoStepTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def test_api_keys_need_a_code(self):
        self.turn_on()
        self.client.post(reverse('create_api_key'), {'name': 'bot', 'confirm_password': PASSWORD})
        self.assertFalse(APIKey.objects.exists())
        self.client.post(reverse('create_api_key'), {'name': 'bot', 'confirm_password': PASSWORD, 'confirm_code': self.code()})
        self.assertTrue(APIKey.objects.filter(user=self.user, name='bot').exists())

    def test_api_keys_ask_every_time(self):
        self.client.post(reverse('create_api_key'), {'name': 'one', 'confirm_password': PASSWORD})
        self.client.post(reverse('create_api_key'), {'name': 'two'})
        self.assertEqual(list(APIKey.objects.values_list('name', flat=True)), ['one'])

    @override_settings(COMPANION_BOT_KEY='k' * 40)
    def test_connecting_discord_needs_a_code(self):
        self.turn_on()
        self.assertContains(self.client.post(reverse('companion_create_code')), 'name="confirm_code"')
        self.assertFalse(DiscordLinkCode.objects.exists())
        self.client.post(reverse('companion_create_code'), {'confirm_code': self.code()})
        self.assertTrue(DiscordLinkCode.objects.filter(user=self.user).exists())

    @override_settings(COMPANION_BOT_KEY='k' * 40)
    def test_connecting_discord_without_two_step_is_unchanged(self):
        self.client.post(reverse('companion_create_code'))
        self.assertTrue(DiscordLinkCode.objects.filter(user=self.user).exists())

    def test_next_step_code_works_after_one_was_used(self):
        # Two sends within the same 30 seconds: the app's next code is accepted.
        self.turn_on()
        for offset in (0, 1):
            self.client.post(reverse('two_step_backup_codes'), {
                'confirm_password': PASSWORD, 'confirm_code': app_code(self.two_step.secret, self.now // STEP_SECONDS + offset),
            })
        self.two_step.refresh_from_db()
        self.assertEqual(self.two_step.last_used_step, self.now // STEP_SECONDS + 1)
