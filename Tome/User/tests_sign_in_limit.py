from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from User.models import SignInAttemptState
from User.password_check import MAX_FAILED_ATTEMPTS


PASSWORD = 'correct horse 42'


class SignInLimitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('holder', password=PASSWORD)

    def sign_in(self, password=PASSWORD, client=None, username='holder', **extra):
        return (client or self.client).post(
            reverse('login'), {'username': username, 'password': password, **extra},
        )

    def lock(self, client=None):
        for _ in range(MAX_FAILED_ATTEMPTS):
            response = self.sign_in('wrong', client)
        return response

    def assertSignedIn(self, client, signed_in=True):
        self.assertEqual('_auth_user_id' in client.session, signed_in)

    def test_locks_after_repeated_wrong_passwords_and_then_opens_again(self):
        for _ in range(MAX_FAILED_ATTEMPTS - 1):
            self.assertContains(self.sign_in('wrong'), 'Invalid password')
        self.assertContains(self.sign_in('wrong'), 'Too many wrong passwords', status_code=429)

        # The right password is refused too, from any new browser.
        for client in (self.client, Client()):
            self.assertEqual(self.sign_in(client=client).status_code, 429)
            self.assertSignedIn(client, False)

        SignInAttemptState.objects.update(locked_until=timezone.now() - timedelta(seconds=1))
        self.sign_in()
        self.assertSignedIn(self.client)

    def test_right_password_on_the_last_attempt_works_and_clears_the_count(self):
        for _ in range(MAX_FAILED_ATTEMPTS - 1):
            self.sign_in('wrong')
        self.sign_in()
        self.assertSignedIn(self.client)
        state = SignInAttemptState.objects.get(user=self.user, known_browser=False)
        self.assertEqual((state.failed_attempts, state.locked_until), (0, None))

    def test_stranger_cannot_lock_the_owner_out_of_a_known_browser(self):
        self.sign_in()
        self.client.post(reverse('logout'))
        self.lock(Client())
        self.sign_in()
        self.assertSignedIn(self.client)

        # The owner signing in does not give the stranger more guesses.
        self.assertEqual(self.sign_in(client=Client()).status_code, 429)

    def test_known_browser_is_limited_too(self):
        self.sign_in()
        self.client.post(reverse('logout'))
        self.assertEqual(self.lock().status_code, 429)
        self.assertEqual(self.sign_in().status_code, 429)

    def test_known_browser_mark_belongs_to_one_account_and_cannot_be_forged(self):
        other = User.objects.create_user('other', password=PASSWORD)
        stranger = Client()
        self.sign_in(client=stranger, username='other')
        stranger.post(reverse('logout'))
        self.lock(Client())
        for value in (stranger.cookies[f'known_browser_{other.pk}'].value, str(self.user.pk)):
            stranger.cookies[f'known_browser_{self.user.pk}'] = value
            self.assertEqual(self.sign_in(client=stranger).status_code, 429)

    def test_one_locked_account_does_not_affect_another(self):
        User.objects.create_user('other', password=PASSWORD)
        self.lock()
        self.sign_in(username='other')
        self.assertSignedIn(self.client)

    def test_admin_sign_in_shares_the_limit(self):
        User.objects.create_superuser('root', password=PASSWORD)
        url = reverse('admin:login')
        for _ in range(MAX_FAILED_ATTEMPTS):
            response = self.client.post(url, {'username': 'root', 'password': 'wrong'})
        self.assertContains(response, 'Too many wrong passwords')
        self.client.post(url, {'username': 'root', 'password': PASSWORD})
        self.assertSignedIn(self.client, False)
        self.assertEqual(self.sign_in(username='root').status_code, 429)

    def test_wrong_password_keeps_the_page_to_return_to(self):
        self.assertContains(self.sign_in('wrong', next='/learn/'), 'name="next" value="/learn/"')
