"""Asset names on pages. Every template can use these without loading them (see TEMPLATES in settings)."""
from django import template
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeData, mark_safe

from Wallet import asset_display
from Wallet.asset_terms import terms_of
from Wallet.asset_tracking import classify_asset_type
from Wallet.models import TrackedAsset


register = template.Library()

ASSET_TYPE_LABELS = {
    TrackedAsset.ASSET_TYPE_MAIN: 'Main asset',
    TrackedAsset.ASSET_TYPE_SUB: 'Sub asset',
    TrackedAsset.ASSET_TYPE_UNIQUE: 'Unique asset',
    TrackedAsset.ASSET_TYPE_MESSAGING: 'Messaging channel',
    TrackedAsset.ASSET_TYPE_QUALIFIER: 'Badge',
    TrackedAsset.ASSET_TYPE_SUB_QUALIFIER: 'Badge under a badge',
    TrackedAsset.ASSET_TYPE_RESTRICTED: 'Members-only coin',
    TrackedAsset.ASSET_TYPE_ADMIN: 'Control token',
}


@register.filter
def market_symbol(symbol):
    """The short name as plain text: for sentences, buttons, choices and attributes."""
    return asset_display.short_name(symbol)


@register.filter
def asset_type_label(symbol):
    canonical = str(symbol or '').strip()
    if canonical.upper() == 'EVR':
        return 'Native coin'
    return ASSET_TYPE_LABELS.get(classify_asset_type(canonical), 'Native asset')


@register.filter
def asset_tooltip(symbol):
    canonical = str(symbol or '').strip()
    label = asset_type_label(canonical)
    return f'{label}: {canonical}' if canonical else label


def _name(symbol, text):
    # site.js uses data-asset to tell two assets with the same short name apart.
    return format_html('<span class="asset-name" data-asset="{}" title="{}">{}</span>', symbol, asset_tooltip(symbol), text)


def _mark(words):
    return format_html(' <span class="asset-mark">{}</span>', words) if words else ''


@register.filter
def asset_label(symbol):
    """The short name with a small mark for its kind: for headings, cards, tables and lists."""
    symbol = asset_display.clean(symbol)
    return format_html('{}{}', _name(symbol, asset_display.bare_name(symbol)), _mark(asset_display.mark(symbol))) if symbol else ''


@register.filter
def asset_name(symbol):
    """The short name alone, where the page says what kind it is some other way."""
    symbol = asset_display.clean(symbol)
    return _name(symbol, asset_display.bare_name(symbol)) if symbol else ''


@register.simple_tag
def pair_label(base, quote):
    """SUB/EVR, with one mark for the kinds of both."""
    base, quote = asset_display.clean(base), asset_display.clean(quote)
    kinds = ' / '.join(filter(None, (asset_display.mark(base), asset_display.mark(quote))))
    return format_html(
        '<span class="asset-pair">{}/{}</span>{}',
        _name(base, asset_display.bare_name(base)), _name(quote, asset_display.bare_name(quote)), _mark(kinds),
    )


@register.simple_tag
def asset_terms(*symbols):
    """What to know before trading or sending these: what a creator earns each time, and who can hold them."""
    terms = filter(None, map(terms_of, dict.fromkeys(symbols)))
    return format_html_join('', '<p class="asset-terms">{}</p>', ((each,) for each in terms))


@register.filter
def terms(symbol):
    return terms_of(symbol)


@register.filter
def shorten(text):
    """A finished sentence, such as a notice, with short names in it."""
    short = asset_display.shorten(text)
    return mark_safe(short) if isinstance(text, SafeData) else short


def _full_names(names):
    names = [name for name in names if name and asset_display.bare_name(name) != name]
    return format_html(
        '<p class="full-names"><span>Full name{}</span> {}</p>', '' if len(names) == 1 else 's',
        format_html_join(' ', '<code>{}</code>', ((name,) for name in names)),
    ) if names else ''


@register.simple_tag
def full_names(*symbols):
    """The full names of what someone is about to pay or get, where the page shows short ones."""
    return _full_names(dict.fromkeys(map(asset_display.clean, symbols)))


@register.simple_tag
def full_names_in(*texts):
    """The same for finished sentences."""
    return _full_names(dict.fromkeys(name for text in texts for name in asset_display.names_in(text)))
