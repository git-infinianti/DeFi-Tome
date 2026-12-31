"""Badges, and the rules of members-only coins.

Evrmore calls a badge a qualifier (#MEMBER) and a members-only coin a restricted asset ($LEMONADE). A badge is put on
an address, and the coin's rule names the badges that an address needs before it can receive any. The network checks
this itself. What is here only finds it out first, so that people read a reason instead of a failed transaction.

Two things about the network that are easy to miss:

- A rule can only name badges like #MEMBER. Whoever has #MEMBER/#GOLD passes for #MEMBER, but no rule can ask for #GOLD.
- A new badge counts from the next block on.
"""
import re

from Tome.rpc_client import RPC

ANYONE = 'true'
MAX_RULE = 80  # without spaces and # marks


class HolderRefused(ValueError):
    """The network would refuse this transfer of a members-only coin. The message is safe to show."""


def is_members_only(asset):
    return str(asset or '').startswith('$')


def is_badge(asset):
    return str(asset or '').startswith('#')


def tags_of(address):
    """The badges on an address."""
    return {str(name) for name in RPC.listtagsforaddress(address) or []}


def make_rule(badges, need_all):
    """The rule that asks for all of these badges, or for one of them. None at all means anyone."""
    names = list(dict.fromkeys(badge.lstrip('#') for badge in badges))
    for name in names:
        if not re.fullmatch(r'[A-Z0-9._]{3,30}', name):
            raise ValueError(f'#{name} can\'t be used in a rule. Only whole badges can, not the ones under them.')
    rule = ('&' if need_all else '|').join(names) or ANYONE
    if len(rule) > MAX_RULE:
        raise ValueError('That is too many badges for one rule. Choose fewer.')
    return rule


def rule_badges(rule):
    """The badges that a rule names, as #NAME."""
    return ['#' + name for name in dict.fromkeys(re.findall(r'[A-Z0-9._]+', str(rule or '')))]


def _clean(rule):
    return re.sub(r'[\s#]', '', str(rule or ''))


def is_simple(rule):
    """Whether a rule only asks for all of some badges, or for one of them."""
    return re.fullmatch(r'[A-Z0-9._]+((&[A-Z0-9._]+)*|(\|[A-Z0-9._]+)*)', _clean(rule)) is not None


def describe_rule(rule):
    """Who can hold a coin, to go after "It can be held by"."""
    rule = _clean(rule)
    if rule in ('', ANYONE):
        return 'anyone'
    if not is_simple(rule):
        return f'addresses that pass this rule: {rule}'
    badges = rule_badges(rule)
    if len(badges) == 1:
        return f'people with the badge {badges[0]}'
    return f'people with {"all of the badges" if "&" in rule else "one of the badges"} {", ".join(badges)}'


def rule_allows(rule, tags):
    """Whether an address with these badges passes. None when only the network can tell."""
    rule = _clean(rule)
    if rule in ('', ANYONE):
        return True
    if not is_simple(rule):
        return None
    has = {tag.partition('/')[0] for tag in tags}
    found = [badge in has for badge in rule_badges(rule)]
    return all(found) if '&' in rule else any(found)


def why_not(asset, sender, receiver):
    """Why the network would refuse to move a members-only coin between two addresses, or an empty string."""
    if RPC.checkglobalrestriction(asset) is True:
        return f'Its creator has paused {asset}, so nobody can send it right now.'
    if sender and RPC.checkaddressrestriction(sender, asset) is True:
        return f'The creator of {asset} has frozen it at the address that would send it.'
    rule = RPC.getverifierstring(asset)
    if rule_allows(rule, tags_of(receiver)) is False:
        return f'{asset} can only be held by {describe_rule(rule)}. The address {receiver} does not qualify.'
    return ''


def check_receiver(asset, receiver):
    """Raise HolderRefused when this address can't receive a coin, whoever sends it. For orders that wait for someone."""
    check_transfer(asset, None, receiver)


def check_transfer(asset, sender, receiver):
    """Raise HolderRefused when the network would not move this asset between the two addresses."""
    if not is_members_only(asset) or sender == receiver:
        return
    try:
        reason = why_not(asset, sender, receiver)
    except Exception:
        return  # the network has the last word anyway
    if reason:
        raise HolderRefused(reason)
