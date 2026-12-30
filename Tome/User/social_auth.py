"""Sign-in with Google and Discord: the OAuth 2.0 authorization code flow with PKCE."""

import base64
import hashlib
import logging
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import jwt
import requests
from django.conf import settings


logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10


class SocialAuthError(Exception):
    """The provider did not confirm who the person is."""


@dataclass(frozen=True)
class SocialIdentity:
    uid: str
    email: str
    email_verified: bool
    label: str
    suggested_username: str


@dataclass(frozen=True)
class Provider:
    key: str
    name: str
    authorize_url: str
    token_url: str
    scope: str
    fetch_identity: object
    extra_params: tuple = ()

    @property
    def client_id(self):
        return getattr(settings, f'{self.key.upper()}_OAUTH_CLIENT_ID')

    @property
    def client_secret(self):
        return getattr(settings, f'{self.key.upper()}_OAUTH_CLIENT_SECRET')

    @property
    def is_configured(self):
        return bool(self.client_id and self.client_secret)


def _google_identity(provider, tokens, nonce):
    # The token came straight from Google over TLS, so its signature needs no
    # separate check (OpenID Connect Core 3.1.3.7). The claims still do.
    claims = jwt.decode(
        tokens['id_token'],
        options={
            'verify_signature': False,
            'verify_aud': True,
            'verify_exp': True,
            'verify_iss': True,
            'require': ['sub', 'aud', 'exp', 'iss'],
        },
        audience=provider.client_id,
        issuer=['https://accounts.google.com', 'accounts.google.com'],
        leeway=60,
    )
    if not secrets.compare_digest(str(claims.get('nonce', '')), nonce):
        raise SocialAuthError('Google returned a token for another sign-in.')
    email = claims.get('email') or ''
    return SocialIdentity(
        uid=str(claims['sub']),
        email=email,
        email_verified=claims.get('email_verified') is True,
        label=email,
        suggested_username=email.partition('@')[0],
    )


def _discord_identity(provider, tokens, nonce):
    response = requests.get(
        'https://discord.com/api/v10/users/@me',
        headers={'Authorization': f"Bearer {tokens['access_token']}"},
        timeout=REQUEST_TIMEOUT_SECONDS,
        allow_redirects=False,
    )
    response.raise_for_status()
    profile = response.json()
    username = profile.get('username') or ''
    return SocialIdentity(
        uid=str(profile['id']),
        email=profile.get('email') or '',
        email_verified=profile.get('verified') is True,
        label=username,
        suggested_username=username,
    )


PROVIDERS = {
    provider.key: provider
    for provider in (
        Provider(
            key='google',
            name='Google',
            authorize_url='https://accounts.google.com/o/oauth2/v2/auth',
            token_url='https://oauth2.googleapis.com/token',
            scope='openid email',
            fetch_identity=_google_identity,
            extra_params=(('prompt', 'select_account'),),
        ),
        Provider(
            key='discord',
            name='Discord',
            authorize_url='https://discord.com/oauth2/authorize',
            token_url='https://discord.com/api/oauth2/token',
            scope='identify email',
            fetch_identity=_discord_identity,
        ),
    )
}


def configured_providers():
    return [provider for provider in PROVIDERS.values() if provider.is_configured]


def new_flow_secrets():
    return {
        'state': secrets.token_urlsafe(32),
        'nonce': secrets.token_urlsafe(32),
        'verifier': secrets.token_urlsafe(64),
    }


def authorization_url(provider, redirect_uri, flow, scope=None):
    digest = hashlib.sha256(flow['verifier'].encode()).digest()
    params = {
        'response_type': 'code',
        'client_id': provider.client_id,
        'redirect_uri': redirect_uri,
        'scope': scope or provider.scope,
        'state': flow['state'],
        'nonce': flow['nonce'],
        'code_challenge': base64.urlsafe_b64encode(digest).rstrip(b'=').decode(),
        'code_challenge_method': 'S256',
        **dict(provider.extra_params),
    }
    return f'{provider.authorize_url}?{urlencode(params)}'


def _with_tokens(provider, code, redirect_uri, flow, use):
    """Trade the one-time code for tokens, and return what use makes of them. The tokens are not kept."""
    try:
        response = requests.post(
            provider.token_url,
            data={
                'grant_type': 'authorization_code',
                'code': code,
                'redirect_uri': redirect_uri,
                'client_id': provider.client_id,
                'client_secret': provider.client_secret,
                'code_verifier': flow['verifier'],
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
            allow_redirects=False,
        )
        response.raise_for_status()
        return use(response.json())
    except (requests.RequestException, jwt.PyJWTError, KeyError, TypeError, ValueError, AttributeError) as error:
        logger.warning('%s sign-in failed: %s: %s', provider.name, type(error).__name__, error)
        raise SocialAuthError(f'{provider.name} did not confirm the sign-in.') from error


def fetch_identity(provider, code, redirect_uri, flow):
    """Trade the one-time code for the person's identity at the provider."""
    return _with_tokens(
        provider, code, redirect_uri, flow,
        lambda tokens: provider.fetch_identity(provider, tokens, flow['nonce']),
    )


# Lets the site write what a Discord server can ask for before it gives a role, and nothing else.
DISCORD_ROLE_SCOPE = 'role_connections.write'


def send_role_facts(provider, code, redirect_uri, flow, facts):
    """Tell Discord the facts about this person. Evrmore Bot tells Discord which facts exist (discord_bot.py)."""
    def send(tokens):
        response = requests.put(
            f'https://discord.com/api/v10/users/@me/applications/{provider.client_id}/role-connection',
            headers={'Authorization': f"Bearer {tokens['access_token']}"},
            json={'platform_name': 'DeFi Tome', 'metadata': facts},
            timeout=REQUEST_TIMEOUT_SECONDS,
            allow_redirects=False,
        )
        response.raise_for_status()

    _with_tokens(provider, code, redirect_uri, flow, send)
