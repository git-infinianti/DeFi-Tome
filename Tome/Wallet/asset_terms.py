"""What people should know before they buy, sell or send an asset: what its creator earns, and who can hold it."""
from django.core.cache import cache

from Tome.rpc_client import RPC, get_current_network_mode

from .asset_display import short_name
from .holder_rules import ANYONE, describe_rule, is_members_only
from .rpc import tolls_work

REMEMBER_SECONDS = 600
# A page can name many assets. After one call without an answer the others are not tried either.
AFTER_FAILURE_SECONDS = 60


def _amount(value):
    return f'{float(value):.8f}'.rstrip('0').rstrip('.')


def _read(name):
    if is_members_only(name):
        rule = str(RPC.getverifierstring(name) or ANYONE)
        return '' if rule.strip() == ANYONE else f'{short_name(name)} can only be held by {describe_rule(rule)}.'
    toll = (RPC.getassetdata(name) or {}).get('toll_amount') or 0
    return f'The creator of {short_name(name)} gets {_amount(toll)} EVR for each one that is sent. Whoever pays the network fee pays that too.' if float(toll) > 0 else ''


def terms_of(name):
    """One sentence, or an empty string when there is nothing special or the node does not answer."""
    name, network = str(name or '').strip(), get_current_network_mode()
    if not name or name == 'EVR' or name.startswith('#') or name.endswith('!') or '~' in name:
        return ''
    if not is_members_only(name) and not cache.get_or_set(f'tolls-work-{network}', tolls_work, REMEMBER_SECONDS):
        return ''
    key, failed = f'asset-terms-{network}-{name.encode().hex()}', f'asset-terms-{network}-no-answer'
    terms = cache.get(key)
    if terms is None:
        if cache.get(failed):
            return ''
        try:
            terms = _read(name)
        except Exception:
            cache.set(failed, 1, AFTER_FAILURE_SECONDS)
            return ''
        cache.set(key, terms, REMEMBER_SECONDS)
    return terms
