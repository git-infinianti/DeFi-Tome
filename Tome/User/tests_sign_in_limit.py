from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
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


@override_settings(SIGN_IN_FAILURES_PER_ADDRESS=4)
class AddressLimitTests(TestCase):
    """Failed sign-ins are also counted per network address, over all accounts."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        for name in ('anna', 'ben', 'cleo'):
            User.objects.create_user(name, password=PASSWORD)

    def sign_in(self, username, password=PASSWORD, client=None, **meta):
        return (client or self.client).post(
            reverse('login'), {'username': username, 'password': password}, **meta,
        )

    def spray(self, client=None, **meta):
        """One wrong password on each of two accounts, twice: few per account, many from one address."""
        for _ in range(2):
            for name in ('anna', 'ben'):
                response = self.sign_in(name, 'wrong', client, **meta)
        return response

    def assertSignedIn(self, client, signed_in=True):
        self.assertEqual('_auth_user_id' in client.session, signed_in)

    def test_spraying_one_password_over_accounts_locks_the_address(self):
        self.assertContains(self.spray(), 'Too many failed sign-ins from your network', status_code=429)
        # No account reached its own limit, yet even the right password of an untouched account is refused.
        self.assertFalse(SignInAttemptState.objects.filter(locked_until__isnull=False).exists())
        for client in (self.client, Client()):
            self.assertContains(self.sign_in('cleo', client=client), 'from your network', status_code=429)
            self.assertSignedIn(client, False)

    def test_other_addresses_are_not_affected(self):
        self.spray()
        client = Client(REMOTE_ADDR='93.184.216.34')
        self.sign_in('cleo', client=client)
        self.assertSignedIn(client)

    def test_known_browser_still_signs_in(self):
        owner = Client()
        self.sign_in('cleo', client=owner)
        owner.post(reverse('logout'))
        self.spray()
        self.sign_in('cleo', client=owner)
        self.assertSignedIn(owner)
        # Being known to one account does not open the others.
        owner.post(reverse('logout'))
        self.assertEqual(self.sign_in('anna', client=owner).status_code, 429)

    def test_guessing_usernames_counts_too(self):
        for name in ('nobody1', 'nobody2', 'nobody3', 'nobody4'):
            self.assertRedirects(self.sign_in(name), reverse('register'))
        # While locked, the page no longer tells whether a name exists.
        self.assertContains(self.sign_in('nobody5'), 'from your network', status_code=429)
        self.assertEqual(self.sign_in('cleo').status_code, 429)

    def test_lock_ends(self):
        self.spray()
        cache.clear()
        self.sign_in('cleo')
        self.assertSignedIn(self.client)

    def test_admin_sign_in_shares_the_address_limit(self):
        User.objects.create_superuser('root', password=PASSWORD)
        self.spray()
        response = self.client.post(reverse('admin:login'), {'username': 'root', 'password': PASSWORD})
        self.assertContains(response, 'Too many failed sign-ins from your network')
        self.assertSignedIn(self.client, False)

    def test_tunnel_header_is_trusted_only_from_the_tunnel(self):
        # From the tunnel on this computer or in Docker, the header names the visitor.
        for tunnel in ('127.0.0.1', '172.18.0.5'):
            cache.clear()
            self.spray(REMOTE_ADDR=tunnel, HTTP_CF_CONNECTING_IP='198.51.100.7')
            self.assertEqual(self.sign_in('cleo', REMOTE_ADDR=tunnel, HTTP_CF_CONNECTING_IP='198.51.100.7').status_code, 429)
            client = Client()
            self.sign_in('cleo', client=client, REMOTE_ADDR=tunnel, HTTP_CF_CONNECTING_IP='198.51.100.8')
            self.assertSignedIn(client)
        # From anywhere else it is ignored, so it cannot dodge the count.
        cache.clear()
        self.spray(REMOTE_ADDR='93.184.216.34', HTTP_CF_CONNECTING_IP='198.51.100.7')
        response = self.sign_in('cleo', REMOTE_ADDR='93.184.216.34', HTTP_CF_CONNECTING_IP='198.51.100.99')
        self.assertEqual(response.status_code, 429)

    @override_settings(SIGN_IN_FAILURES_PER_ADDRESS=0)
    def test_zero_turns_it_off(self):
        self.spray()
        self.spray()
        self.sign_in('cleo')
        self.assertSignedIn(self.client)
