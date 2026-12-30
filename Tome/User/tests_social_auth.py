import base64
import hashlib
import time
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import jwt
import requests
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from User.models import EmailVerification, SocialAccount
from User.social_views import FLOW_SESSION_KEY, SIGNUP_SESSION_KEY


PASSWORD = 'correct horse 42'
SIGNUP = {'username': 'newbie', 'password': PASSWORD, 'confirm_password': PASSWORD}


def response(payload):
    return Mock(json=lambda: payload, raise_for_status=lambda: None)


@override_settings(
    GOOGLE_OAUTH_CLIENT_ID='google-id',
    GOOGLE_OAUTH_CLIENT_SECRET='google-secret',
    DISCORD_OAUTH_CLIENT_ID='discord-id',
    DISCORD_OAUTH_CLIENT_SECRET='discord-secret',
)
class SocialAuthTestCase(TestCase):
    def start(self, provider='google', **data):
        result = self.client.post(reverse('social_start', args=[provider]), data)
        self.assertEqual(result.status_code, 302, result)
        return {key: values[0] for key, values in parse_qs(urlsplit(result['Location']).query).items()}

    def finish(self, provider='google', query=None, sent=None, **claims):
        """Return from the provider, which vouches for the given claims."""
        sent = sent or self.start(provider)
        if provider == 'google':
            claims = {
                'iss': 'https://accounts.google.com', 'aud': 'google-id', 'sub': '1001',
                'exp': int(time.time()) + 600, 'nonce': sent['nonce'],
                'email': 'new.person@example.com', 'email_verified': True, **claims,
            }
            tokens = {'id_token': jwt.encode(claims, 'k' * 32, algorithm='HS256')}
            profile = None
        else:
            tokens = {'access_token': 'token'}
            profile = {
                'id': '2002', 'username': 'gamer', 'email': 'gamer@example.com', 'verified': True, **claims,
            }
        with (
            patch('User.social_auth.requests.post', return_value=response(tokens)) as self.token_call,
            patch('User.social_auth.requests.get', return_value=response(profile)),
        ):
            return self.client.get(
                reverse('social_callback', args=[provider]),
                {'code': 'abc', 'state': sent['state']} if query is None else query,
                follow=True,
            )

    def signed_in_user(self):
        user_id = self.client.session.get('_auth_user_id')
        return User.objects.get(pk=user_id) if user_id else None


class SignUpTests(SocialAuthTestCase):
    def test_new_person_chooses_username_and_wallet_password(self):
        for provider, username, email in (
            ('google', 'new.person', 'new.person@example.com'),
            ('discord', 'gamer', 'gamer@example.com'),
        ):
            with self.subTest(provider):
                page = self.finish(provider)
                self.assertRedirects(page, reverse('social_signup'))
                self.assertContains(page, f'value="{username}"')
                self.assertFalse(User.objects.filter(email=email).exists())

                self.client.post(reverse('social_signup'), {**SIGNUP, 'username': username})
                user = self.signed_in_user()
                self.assertEqual((user.username, user.email), (username, email))
                self.assertTrue(user.check_password(PASSWORD))
                self.assertTrue(user.email_verification.is_verified)
                self.assertNotIn(SIGNUP_SESSION_KEY, self.client.session)

                self.client.logout()
                self.finish(provider)
                self.assertEqual(self.signed_in_user(), user)
                self.client.logout()

    def test_bad_details_are_explained_and_create_nothing(self):
        User.objects.create_user('Taken', 'taken@example.com', PASSWORD)
        self.finish()
        for change, message in (
            ({'username': 'taken'}, 'That username is taken'),
            ({'username': 'no spaces'}, 'Enter a valid username'),
            ({'username': ''}, 'This field cannot be blank'),
            ({'confirm_password': 'other'}, 'The two passwords are different'),
            ({'password': '12345678', 'confirm_password': '12345678'}, 'too common'),
        ):
            with self.subTest(message):
                page = self.client.post(reverse('social_signup'), {**SIGNUP, **change})
                self.assertContains(page, message, status_code=400)
        self.assertEqual(User.objects.count(), 1)

    def test_sign_up_page_needs_a_recent_confirmation(self):
        self.assertRedirects(self.client.post(reverse('social_signup'), SIGNUP), reverse('register'))
        self.finish()
        session = self.client.session
        session[SIGNUP_SESSION_KEY] = {**session[SIGNUP_SESSION_KEY], 'started_at': 0}
        session.save()
        self.assertRedirects(self.client.post(reverse('social_signup'), SIGNUP), reverse('register'))
        self.assertFalse(User.objects.exists())

    def test_unverified_or_missing_email_is_refused(self):
        for provider, claims in (
            ('google', {'email_verified': False}),
            ('discord', {'verified': False}),
            ('discord', {'email': None}),
        ):
            with self.subTest(provider=provider, claims=claims):
                self.assertRedirects(self.finish(provider, **claims), reverse('login'))
                self.assertNotIn(SIGNUP_SESSION_KEY, self.client.session)

    def test_matching_email_does_not_open_an_existing_account(self):
        User.objects.create_user('owner', 'New.Person@example.com', PASSWORD)
        page = self.finish()
        self.assertRedirects(page, reverse('login'))
        self.assertContains(page, 'You already have an account with this email')
        self.assertIsNone(self.signed_in_user())
        self.assertFalse(SocialAccount.objects.exists())


class SignInTests(SocialAuthTestCase):
    def setUp(self):
        self.user = User.objects.create_user('holder', 'holder@example.com', PASSWORD)
        SocialAccount.objects.create(user=self.user, provider='google', uid='1001')

    def test_request_to_the_provider(self):
        sent = self.start()
        self.assertEqual(sent['redirect_uri'], 'http://testserver/user/social/google/callback/')
        self.assertEqual(sent['client_id'], 'google-id')
        self.assertNotIn('google-secret', str(sent))
        self.finish(sent=sent)
        posted = self.token_call.call_args.kwargs['data']
        digest = hashlib.sha256(posted['code_verifier'].encode()).digest()
        self.assertEqual(sent['code_challenge'], base64.urlsafe_b64encode(digest).rstrip(b'=').decode())
        self.assertEqual(posted['redirect_uri'], sent['redirect_uri'])

    def test_sign_in_goes_by_id_and_keeps_local_destinations_only(self):
        for next_url, expected in (('/learn/', '/learn/'), ('https://evil.example/', '/')):
            with self.subTest(next_url):
                sent = self.start(next=next_url)
                self.assertRedirects(self.finish(sent=sent, email='changed@example.com'), expected)
                self.assertEqual(self.signed_in_user(), self.user)
                self.client.logout()

    def test_turned_off_account_cannot_sign_in(self):
        self.user.is_active = False
        self.user.save()
        self.finish()
        self.assertIsNone(self.signed_in_user())

    def test_untrustworthy_returns_are_refused(self):
        cases = (
            {'query': {'code': 'abc', 'state': 'wrong'}},
            {'query': {'code': 'abc'}},
            {'query': {'code': 'abc', 'state': 'é'}},
            {'query': {'error': 'access_denied', 'state': None}},
            {'aud': 'another-app'},
            {'iss': 'https://evil.example'},
            {'exp': 1},
            {'nonce': 'replayed'},
        )
        for case in cases:
            with self.subTest(case):
                sent = self.start()
                if 'error' in case.get('query', {}):
                    case['query']['state'] = sent['state']
                self.assertRedirects(self.finish(sent=sent, **case), reverse('login'))
                self.assertIsNone(self.signed_in_user())

    def test_a_return_works_once_in_time_and_for_its_own_provider(self):
        sent = self.start()
        self.finish(sent=sent)
        self.client.logout()
        self.finish(sent=sent)
        self.assertIsNone(self.signed_in_user())

        sent = self.start('discord')
        self.finish('google', sent=sent)
        self.assertIsNone(self.signed_in_user())

        sent = self.start()
        session = self.client.session
        session[FLOW_SESSION_KEY] = {**session[FLOW_SESSION_KEY], 'started_at': 0}
        session.save()
        self.finish(sent=sent)
        self.assertIsNone(self.signed_in_user())

    def test_provider_outage_shows_a_message(self):
        sent = self.start()
        with patch('User.social_auth.requests.post', side_effect=requests.ConnectionError('down')):
            page = self.client.get(
                reverse('social_callback', args=['google']), {'code': 'abc', 'state': sent['state']}, follow=True,
            )
        self.assertContains(page, 'Google could not confirm it was you')

    def test_start_must_be_a_form_submission(self):
        self.assertEqual(self.client.get(reverse('social_start', args=['google'])).status_code, 405)
        self.assertEqual(self.client.post(reverse('social_start', args=['myspace'])).status_code, 404)


class ConnectTests(SocialAuthTestCase):
    def setUp(self):
        self.user = User.objects.create_user('holder', 'holder@example.com', PASSWORD)
        self.client.force_login(self.user)

    def test_connecting_and_removing_need_the_password(self):
        page = self.client.post(reverse('social_start', args=['google']))
        self.assertContains(page, 'connect another way to sign in')
        self.assertNotIn(FLOW_SESSION_KEY, self.client.session)

        page = self.finish(sent=self.start(confirm_password=PASSWORD))
        self.assertRedirects(page, reverse('settings'))
        self.assertContains(page, 'Connected as new.person@example.com')
        self.assertEqual(self.user.social_accounts.get().uid, '1001')

        remove = reverse('social_disconnect', args=['google'])
        self.client.post(remove)
        self.assertTrue(self.user.social_accounts.exists())
        self.client.post(remove, {'confirm_password': PASSWORD})
        self.assertFalse(self.user.social_accounts.exists())

    def test_one_identity_belongs_to_one_account(self):
        other = User.objects.create_user('other', password=PASSWORD)
        SocialAccount.objects.create(user=other, provider='google', uid='1001')
        page = self.finish(sent=self.start(confirm_password=PASSWORD))
        self.assertContains(page, 'already belongs to another DeFi Tome account')
        self.assertFalse(self.user.social_accounts.exists())

    def test_second_account_of_one_provider_is_refused(self):
        SocialAccount.objects.create(user=self.user, provider='google', uid='older')
        page = self.finish(sent=self.start(confirm_password=PASSWORD))
        self.assertContains(page, 'Remove it first')
        self.assertEqual(self.user.social_accounts.get().uid, 'older')

    def test_a_flow_cannot_finish_for_a_different_person(self):
        sent = self.start(confirm_password=PASSWORD)
        flow = self.client.session[FLOW_SESSION_KEY]
        self.client.force_login(User.objects.create_user('other', password=PASSWORD))
        session = self.client.session
        session[FLOW_SESSION_KEY] = flow
        session.save()
        self.finish(sent=sent)
        self.assertFalse(SocialAccount.objects.exists())


class AvailabilityTests(SocialAuthTestCase):
    def test_buttons_follow_the_configuration(self):
        for page in ('login', 'register'):
            shown = self.client.get(reverse(page), {'next': '/learn/'})
            self.assertContains(shown, 'Continue with Google')
            self.assertContains(shown, 'Continue with Discord')
            self.assertContains(shown, 'name="next" value="/learn/"')
        with override_settings(GOOGLE_OAUTH_CLIENT_SECRET='', DISCORD_OAUTH_CLIENT_ID=''):
            self.assertNotContains(self.client.get(reverse('login')), 'Continue with')
            self.assertEqual(self.client.post(reverse('social_start', args=['google'])).status_code, 404)


class DiscordRoleTests(SocialAuthTestCase):
    def setUp(self):
        self.user = User.objects.create_user('holder', 'holder@example.com', PASSWORD)
        EmailVerification.objects.create(user=self.user, is_verified=True)
        self.url = reverse('discord_role')

    def ask(self):
        sent = self.client.post(self.url)
        return {key: values[0] for key, values in parse_qs(urlsplit(sent['Location']).query).items()}

    def come_back(self, sent, put=None, **query):
        with (
            patch('User.social_auth.requests.post', return_value=response({'access_token': 'token'})),
            patch('User.social_auth.requests.put', return_value=put or response({})) as self.put,
        ):
            return self.client.get(
                reverse('social_callback', args=['discord']), {'code': 'abc', 'state': sent['state'], **query}, follow=True,
            )

    def test_sends_only_the_two_facts(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.url), 'Continue with Discord')
        sent = self.ask()
        self.assertEqual(sent['scope'], 'role_connections.write')
        self.assertEqual(sent['redirect_uri'], 'http://testserver/user/social/discord/callback/')
        self.assertContains(self.come_back(sent), 'Go back to Discord')
        self.assertEqual(
            self.put.call_args.args[0],
            'https://discord.com/api/v10/users/@me/applications/discord-id/role-connection',
        )
        self.assertEqual(self.put.call_args.kwargs['headers'], {'Authorization': 'Bearer token'})
        self.assertEqual(self.put.call_args.kwargs['json'], {
            'platform_name': 'DeFi Tome',
            'metadata': {'email_confirmed': '1', 'member_since': self.user.date_joined.isoformat()},
        })
        # It is no way to sign in.
        self.assertFalse(SocialAccount.objects.exists())

    def test_unconfirmed_email(self):
        EmailVerification.objects.update(is_verified=False)
        self.client.force_login(self.user)
        self.come_back(self.ask())
        self.assertEqual(self.put.call_args.kwargs['json']['metadata']['email_confirmed'], '0')

    def test_nothing_is_sent_when_refused_forged_or_signed_out(self):
        self.client.force_login(self.user)
        self.assertContains(self.come_back(self.ask(), code=''), 'nothing changed')
        self.put.assert_not_called()
        self.assertContains(self.come_back(self.ask(), state='other'), 'expired')
        self.put.assert_not_called()
        sent = self.ask()
        self.client.logout()
        self.come_back(sent)
        self.put.assert_not_called()

    def test_failure_at_discord_is_explained(self):
        self.client.force_login(self.user)
        refusal = Mock(raise_for_status=Mock(side_effect=requests.HTTPError('403')))
        with self.assertLogs('User.social_auth', 'WARNING'):
            self.assertContains(self.come_back(self.ask(), put=refusal), 'Discord did not accept that')

    def test_people_without_an_account_can_make_one_and_come_back(self):
        login = self.client.get(self.url, follow=True)
        self.assertRedirects(login, f'{reverse("login")}?next={self.url}')
        self.assertContains(login, f'{reverse("register")}?next={self.url}')
        self.assertContains(self.client.get(reverse('register'), {'next': self.url}), f'name="next" value="{self.url}"')

    @override_settings(DISCORD_OAUTH_CLIENT_SECRET='')
    def test_without_keys_it_says_so(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.url), 'not set up yet')
        self.assertContains(self.client.post(self.url), 'not set up yet')
