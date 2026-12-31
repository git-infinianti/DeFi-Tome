"""What two copies of DeFi Tome tell each other so that people of one can play at a casino of the other.

Everything travels through the player's own browser, so no site ever has to open an address that a stranger named.
A letter is a small JSON text with a signature of an Evrmore address: the player's for a pass, the casino's for a bill.
"""
import base64
import binascii
import hashlib
import hmac
import json
import re
from urllib.parse import urlsplit

from django.conf import settings

from Practice.chain import PracticeError
from Tome.rpc_client import RPC

VERSION = 1
MAX_LETTER = 12_000
ADDRESS = re.compile('[1-9A-HJ-NP-Za-km-z]{26,36}')
TOKEN = re.compile('[0-9a-f]{32}')
TICKET = re.compile('[0-9a-f]{64}')


class LetterError(Exception):
    """A letter that can't be read, isn't signed or isn't for this site. The text can be shown."""


def own_url():
    """Where the browsers of other people reach this site, or '' when it has no address of its own."""
    return clean_url(getattr(settings, 'PUBLIC_SITE_URL', '')) or ''


def clean_url(url, any_scheme=False):
    """'https://name[:port]' without anything after it, or None. any_scheme: also http, for a site on somebody's own computer."""
    if not isinstance(url, str) or len(url) > 200:
        return None
    try:
        parts = urlsplit(url)
        port = f':{parts.port}' if parts.port else ''
    except ValueError:
        return None
    host = (parts.hostname or '').lower()
    if parts.scheme not in (('https', 'http') if any_scheme else ('https',)) or parts.username or parts.password:
        return None
    if not re.fullmatch(r'[a-z0-9.-]{1,120}|[0-9a-f:]{2,45}', host) or parts.path not in ('', '/') or parts.query or parts.fragment:
        return None
    return f'{parts.scheme}://{f"[{host}]" if ":" in host else host}{port}'


# In place of an address: the key of a copy that only the relays reach.
NOSTR = 'nostr:'


def own_place():
    """Where this site lets people in: at its address, or else over the relays. '' when it does neither."""
    from DeFi.shared_swaps import _site
    from Lightning import relays
    return own_url() or (NOSTR + _site() if relays.is_configured() else '')


def is_nostr(place):
    return isinstance(place, str) and bool(re.fullmatch(NOSTR + '[0-9a-f]{64}', place))


def clean_place(place):
    """An address or the key of a copy, or None."""
    return place if is_nostr(place) else clean_url(place)


def door(place):
    """What goes in front of the addresses of another copy, for the browser of somebody here."""
    return f'/arcade/over/{place.removeprefix(NOSTR)}' if is_nostr(place) else place


def place_name(place):
    """What people read about where a copy is."""
    return f'a copy without a web address ({place.removeprefix(NOSTR)[:8]})' if is_nostr(place) else place


def _statement(kind, content):
    return f'DeFi Tome casino {kind} {VERSION}\n' + json.dumps(content, sort_keys=True, separators=(',', ':'))


def sign(kind, content, wif):
    """A letter as text that fits in a form or an address."""
    try:
        proof = RPC.signmessagewithprivkey(wif, _statement(kind, content))
    except Exception as exc:
        raise PracticeError('The Evrmore node can\'t be reached right now. Try again in a moment.') from exc
    text = json.dumps({'content': content, 'proof': proof}, separators=(',', ':'))
    return base64.urlsafe_b64encode(text.encode()).decode()


def is_signed(kind, content, proof, address):
    if not isinstance(proof, str) or len(proof) > 120:
        return False
    try:
        return RPC.verifymessage(address, proof, _statement(kind, content)) is True
    except Exception:  # The node refuses a proof that is not even a signature.
        return False


def read(kind, text, fields, signer):
    """The content of a letter with exactly these fields, signed by the address that signer(content) names."""
    wrong = LetterError('This link is damaged or incomplete. Go back and try again.')
    if not isinstance(text, str) or len(text) > MAX_LETTER:
        raise wrong
    try:
        letter = json.loads(base64.b64decode(text, altchars=b'-_', validate=True))
        content, proof = letter['content'], letter['proof']
    except (ValueError, KeyError, TypeError, RecursionError, binascii.Error) as exc:
        raise wrong from exc
    if not isinstance(content, dict) or set(content) != set(fields):
        raise wrong
    address = signer(content)
    if not isinstance(address, str) or not ADDRESS.fullmatch(address):
        raise wrong
    if not is_signed(kind, content, proof, address):
        raise LetterError('This link is not signed by who it names, or the Evrmore node can\'t be reached right now. Go back and try again.')
    return content


def ticket_id(ticket):
    """What names a ticket without giving it away."""
    return hashlib.sha256(ticket.encode()).hexdigest()[:16]


def _code(ticket, content):
    return hmac.digest(bytes.fromhex(ticket), _statement('ticket', content).encode(), 'sha256').hex()


def sign_with_ticket(ticket, content):
    """A letter to the site that gave out a ticket. Only that site and the one that got the ticket can make it."""
    text = json.dumps({'ticket': ticket_id(ticket), 'content': content, 'code': _code(ticket, content)}, separators=(',', ':'))
    return base64.urlsafe_b64encode(text.encode()).decode()


def read_with_ticket(text, fields, tickets):
    """(content, ticket) of such a letter. tickets: ticket id -> ticket."""
    try:
        letter = json.loads(base64.b64decode(text, altchars=b'-_', validate=True)) if len(text) <= MAX_LETTER else {}
        ticket, content = tickets.get(letter['ticket']), letter['content']
        if not isinstance(content, dict) or set(content) != set(fields) or not all(isinstance(value, str) for value in content.values()):
            raise ValueError
        if ticket is None:
            raise LetterError('This site doesn\'t know who sent you here. Open the game again from the arcade here and retry. Nothing was sent.')
        if not hmac.compare_digest(_code(ticket, content).encode(), str(letter['code']).encode()):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, binascii.Error) as exc:
        raise LetterError('This link is damaged or incomplete. Go back and try again. Nothing was sent.') from exc
    return content, ticket


def note_of(token):
    """What the payment of a bill carries, so that nobody can claim the payment of somebody else."""
    return hashlib.sha256(f'DeFi Tome casino payment {token}'.encode()).hexdigest()
