"""How asset names are shown to people: the short name, and separately what kind of asset it is.

TOME0808/SUB is shown as SUB with a "Sub" mark. This is only for display. Links, forms, stored
records and transactions always use the full name, and pages where people pay or agree to something
also show it, because two different assets can have the same short name.

static/js/site.js holds the same rules for lists that are drawn in the browser.
"""
import re

from Wallet.asset_tracking import classify_asset_type
from Wallet.models import TrackedAsset

KIND_MARKS = {
    TrackedAsset.ASSET_TYPE_MAIN: 'Main',
    TrackedAsset.ASSET_TYPE_SUB: 'Sub',
    TrackedAsset.ASSET_TYPE_UNIQUE: 'Unique',
    TrackedAsset.ASSET_TYPE_MESSAGING: 'Channel',
    TrackedAsset.ASSET_TYPE_QUALIFIER: 'Badge',
    TrackedAsset.ASSET_TYPE_SUB_QUALIFIER: 'Sub badge',
    TrackedAsset.ASSET_TYPE_RESTRICTED: 'Members-only',
    TrackedAsset.ASSET_TYPE_ADMIN: 'Control',
}
_NO_MARK_IN_TEXT = {TrackedAsset.ASSET_TYPE_MAIN, TrackedAsset.ASSET_TYPE_SUB}

# Names inside a sentence. A main asset needs no change, so only names with a / # ~ or $ are found.
# A name never ends in punctuation, so the full stop of a sentence stays outside.
_WORD = r'[A-Z0-9](?:[A-Z0-9._]*[A-Z0-9])?'
_TAG = r'[A-Za-z0-9](?:[-A-Za-z0-9@$%&*_.:]*[A-Za-z0-9])?'
_IN_TEXT = re.compile(
    rf'(?<![\w./$#~:-])(?=[$#]?[A-Z0-9._]*[A-Z])[$#]?{_WORD}(?:/#?{_WORD})*(?:[#~]{_TAG}|!)?(?![\w/])'
)


def clean(symbol):
    return str(symbol or '').strip()


def mark(symbol):
    """What kind of asset it is, in one or two words. EVR is the network's own coin and needs none."""
    symbol = clean(symbol)
    return '' if not symbol or symbol.upper() == 'EVR' else KIND_MARKS[classify_asset_type(symbol)]


def bare_name(symbol):
    """The last part of a name without its signs. Only for places that show the kind beside it."""
    last = clean(symbol).rstrip('!').rsplit('/', 1)[-1].lstrip('$#')
    above, sign, tag = last.partition('#') if '#' in last else last.partition('~')
    if not sign or not tag:
        return last
    # GALLERY#1 would only leave "1", which says nothing.
    return tag if any(letter.isalpha() for letter in tag) else f'{above} #{tag}'


def short_name(symbol):
    """The short name for plain text, such as a button or a choice in a list."""
    symbol = clean(symbol)
    if not symbol or classify_asset_type(symbol) in _NO_MARK_IN_TEXT:
        return bare_name(symbol)
    return f'{bare_name(symbol)} ({mark(symbol).lower()})'


def pair_name(base, quote):
    return f'{short_name(base)}/{short_name(quote)}'


def names_in(text):
    """Every full name in a text that is shown shorter, once each."""
    found = (each.group() for each in _IN_TEXT.finditer(str(text or '')))
    return list(dict.fromkeys(name for name in found if _is_long(name)))


def shorten(text):
    """A sentence with the short names of the assets in it."""
    return _IN_TEXT.sub(lambda found: short_name(found.group()) if _is_long(found.group()) else found.group(), str(text or ''))


def _is_long(name):
    root = re.split(r'[/#~]', name.lstrip('$#'), maxsplit=1)[0]
    # Words such as SOLD! or A/B are not assets: a name starts with at least three characters.
    return len(root) >= 3 and (any(sign in name for sign in '/#~') or name.startswith('$'))
