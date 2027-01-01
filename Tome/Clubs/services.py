"""Badges and members-only coins: what the network says about them, and changing it.

Everything that changes something is one transaction (Chain/chain.py). Whoever asks for it pays for it.
"""
import re
from decimal import Decimal

from django.core.cache import cache

from Listings.dec_service import _primary_address_and_wif
from Chain.actions import perform, undo_for
from Chain.chain import (
    CHANGE_COST,
    EVR,
    ISSUE_COSTS,
    TAG_COST,
    AtomicTransaction,
    ChainError,
    call,
    coin_data,
    parse_amount,
    spendable_outputs,
    to_amount,
    tolls_work,
    user_addresses,
    user_party,
)
from Chain.issuer import publish_metadata
from Tome.rpc_client import RPC, get_current_network_mode
from Wallet import holder_rules
from Wallet.asset_creation import name_problem
from Wallet.models import AssetCreationRequest, WalletAddress

from .models import Club, JoinRequest

ADDRESS = re.compile('[1-9A-HJ-NP-Za-km-z]{26,36}')
MAX_COINS = 500  # members-only coins to look through
SHOWN_MEMBERS = 100
MAX_WAITING = 200  # requests to join one club
RULES_SECONDS = 60


# ---------- Reading ----------

def purse(user):
    """Everything in someone's wallet: name -> amount."""
    addresses = user_addresses(user)
    if not addresses:
        return {}
    return {
        entry['assetName']: to_amount(entry['balance'])
        for entry in call('getaddressbalance', {'addresses': addresses}, True) or [] if entry['balance'] > 0
    }


def badge_addresses(user):
    """Where someone's badge goes: the address that gets their coins, and the one that trades on the market."""
    party = user_party(user)
    first = [party.change]
    if getattr(user, 'user_wallet', None):
        first.append(_primary_address_and_wif(user, get_current_network_mode())[0])
    return list(dict.fromkeys(first))


def badges_on(addresses):
    """All badges on these addresses, sorted."""
    return sorted({name for address in addresses for name in call('listtagsforaddress', address) or []})


def without(badge, addresses):
    """Those of the addresses that don't have the badge yet."""
    return [address for address in addresses if badge not in (call('listtagsforaddress', address) or [])]


def is_member(club, user):
    return club.badge in badges_on(user_addresses(user))


def levels(badge):
    """The badges under a badge, such as #MEMBER/#GOLD."""
    if '/' in badge:
        return []
    return sorted(name for name in call('listassets', f'{badge}/*') or [] if name.startswith(f'{badge}/#'))


def members(badge):
    """Addresses that have this badge or one under it: address -> the badges it has."""
    found = {}
    for name in [badge, *levels(badge)]:
        for address in call('listaddressesfortag', name) or []:
            found.setdefault(address, []).append(name)
    return found


def coin_rules():
    """All members-only coins on the network: name -> the rule for holding it."""
    key = f'clubs-rules-{get_current_network_mode()}'
    if (rules := cache.get(key)) is None:
        rules = {}
        for name in sorted(call('listassets', '$*') or [])[:MAX_COINS]:
            try:
                rules[name] = str(RPC.getverifierstring(name))
            except Exception:  # it has none
                continue
        cache.set(key, rules, RULES_SECONDS)
    return rules


def forget_rules():
    cache.delete(f'clubs-rules-{get_current_network_mode()}')


def coins_for(badge):
    """The members-only coins whose rule names this badge."""
    return [name for name, rule in coin_rules().items() if badge in holder_rules.rule_badges(rule)]


def own_coins(user):
    """The members-only coins that someone controls."""
    held = purse(user)
    return [name for name in coin_rules() if f'{name[1:]}!' in held]


def known_badges(user, *also):
    """Badges to choose from in a rule: one's own, those of clubs here, and any that are used already."""
    names = {name for name in purse(user) if name.startswith('#')}
    names.update(Club.objects.here().values_list('badge', flat=True), also)
    return sorted(name for name in names if '/' not in name)


def read_address(value):
    address = str(value or '').strip()
    if not ADDRESS.fullmatch(address) or not (call('validateaddress', address) or {}).get('isvalid'):
        raise ChainError('That is not an Evrmore address of this network.')
    return address


# ---------- Badges ----------

def _holder_of(user, badge):
    """The address in someone's wallet that has the badge itself."""
    party = user_party(user)
    outputs = spendable_outputs(party.addresses, badge)
    if not outputs:
        raise ChainError(f'The badge {badge} itself is not in your wallet, so you can\'t give it out.')
    return WalletAddress.objects.get(
        address=outputs[0].address, wallet=user.user_wallet, network_mode=get_current_network_mode(),
    )


def follow_badge(club):
    """Notice when the badge itself has moved within its owner's wallet, for example after getting a new one."""
    try:
        vault = _holder_of(club.owner, club.badge)
    except ChainError:
        return
    if vault.pk != club.vault_id:
        club.vault = vault
        club.save()


def badge_name(typed, under=''):
    """The full name of a new badge, or a ChainError that says what is wrong with it."""
    typed = str(typed or '').strip().upper().removeprefix(f'{under}/').lstrip('#')
    name = f'{under}/#{typed}' if under else f'#{typed}'
    kind = AssetCreationRequest.KIND_SUB_QUALIFIER if under else AssetCreationRequest.KIND_QUALIFIER
    if problem := name_problem(kind, name):
        raise ChainError(problem)
    if call('getassetdata', name):
        raise ChainError(f'{name} is already taken. Choose another name.')
    return name


def new_badge(user, name, title, about, *, under='', record=None):
    """Make a badge, or one under a badge that this person has. Returns its ChainAction."""
    name = badge_name(name, under)
    party = user_party(user)
    cid = publish_metadata(
        name, name=title, description=about or f'A badge for {title}.', type='Access', kind='sub_qualifier' if under else 'qualifier',
        use=f'The badge of {title}. Its holder puts it on the addresses of members; members-only coins can ask for it.', game='Clubs',
    )
    build = AtomicTransaction(party)
    if under:
        build.issue_asset('sub_qualifier', name, party.change, metadata_cid=cid, owner=party)
    else:
        build.issue_asset('qualifier', name, party.change, metadata_cid=cid)
    return name, perform(user, 'badge_new', f'Made the badge {name}', build, record=record and (lambda action: record(name, action)))


@undo_for('badge_new')
def _undo_new_badge(action):
    Club.objects.filter(action=action).delete()


def give(user, badge, addresses):
    """Put a badge on addresses that don't have it yet. user has the badge itself, and pays."""
    addresses = without(badge, addresses)
    if not addresses:
        raise ChainError('That address has the badge already.')
    party = user_party(user)
    build = AtomicTransaction(party)
    build.tag(party, badge, addresses)
    return perform(user, 'badge_give', f'Gave the badge {badge} to {_who(addresses)}', build)


def take_back(user, badge, addresses):
    addresses = [address for address in addresses if address not in without(badge, addresses)]
    if not addresses:
        raise ChainError('That address does not have the badge.')
    party = user_party(user)
    build = AtomicTransaction(party)
    build.tag(party, badge, addresses, remove=True)
    return perform(user, 'badge_take', f'Took the badge {badge} back from {_who(addresses)}', build)


def _who(addresses):
    return addresses[0] if len(addresses) == 1 else f'{len(addresses)} addresses'


# ---------- Clubs ----------

def open_club(user, badge, **terms):
    """Make a page for a badge that is in someone's wallet already. Costs nothing."""
    if Club.objects.here().filter(badge=badge).exists():
        raise ChainError(f'{badge} has a page already.')
    return Club.objects.create(badge=badge, owner=user, vault=_holder_of(user, badge), **terms)


def start_club(user, name, **terms):
    """Make a new badge and its page. Returns (badge, ChainAction)."""
    party = user_party(user)
    vault = WalletAddress.objects.get(
        address=party.change, wallet=user.user_wallet, network_mode=get_current_network_mode(),
    )

    def record(badge, action):
        Club.objects.create(badge=badge, owner=user, vault=vault, action=action, **terms)
    return new_badge(user, name, terms['title'], terms.get('about', ''), record=record)


def join_cost(club, addresses):
    """What joining costs without the network fee: the price, and what Evrmore destroys for each address."""
    return club.price + to_amount(TAG_COST * len(addresses))


def join(user, club, addresses, price):
    """Pay for a badge and get it, in one transaction. The club's owner signs for the badge by having opened the club."""
    if club.joining != Club.OPEN:
        raise ChainError('This club does not let people join by themselves right now.')
    if price != club.price:
        raise ChainError('The price has changed. Look again and retry.')
    addresses = without(club.badge, addresses)
    if not addresses:
        raise ChainError('You are in this club already.')
    member, owner = user_party(user), user_party(club.owner)
    build = AtomicTransaction(member)
    if club.price:
        build.move(member, owner.change, EVR, club.price)
    build.tag(owner, club.badge, addresses)
    return perform(user, 'club_join', f'Joined {club.title}', build)


def leave(user, club, addresses, member=None):
    """Take one's own badges of a club off. Anyone may, whenever they want, and pays the network fee.

    The addresses have to be the user's own. member: who pays, if it is not their whole wallet.
    """
    mine = [address for address in addresses if address not in without(club.badge, addresses)]
    if not mine:
        raise ChainError('You don\'t have the badge of this club.')
    member, owner = member or user_party(user), user_party(club.owner)
    build = AtomicTransaction(member)
    build.tag(owner, club.badge, mine, remove=True)
    return perform(user, 'club_leave', f'Left {club.title}', build)


def ask_to_join(club, addresses, note, *, user=None, site=''):
    if club.joining != Club.ASK:
        raise ChainError('This club does not take requests right now.')
    if not without(club.badge, addresses):
        raise ChainError('You are in this club already.')
    if club.requests.filter(status=JoinRequest.WAITING).count() >= MAX_WAITING:
        raise ChainError('Many people are waiting for an answer already. Try again later.')
    request, is_new = JoinRequest.objects.get_or_create(
        club=club, address=addresses[0], defaults={'addresses': addresses, 'note': note, 'user': user, 'site': site},
    )
    if not is_new:
        if request.status == JoinRequest.WAITING:
            raise ChainError('You asked already. The owner of the club has not answered yet.')
        # Accepted people who lost the badge, and declined ones, can ask again a day later.
        if request.status == JoinRequest.DECLINED and not cache.add(f'club-again-{request.pk}', 1, 24 * 3600):
            raise ChainError('The owner of the club said no. You can ask again tomorrow.')
        request.addresses, request.note, request.status = addresses, note, JoinRequest.WAITING
        request.save()
    return request


def answer(user, request, is_yes):
    """Accept or decline someone. Accepting gives them the badge, and the owner pays for that."""
    action = None
    if is_yes and (missing := without(request.club.badge, request.addresses)):
        action = give(user, request.club.badge, missing)
    request.status = JoinRequest.ACCEPTED if is_yes else JoinRequest.DECLINED
    request.save(update_fields=['status'])
    if not is_yes:
        cache.add(f'club-again-{request.pk}', 1, 24 * 3600)
    return action


# ---------- Members-only coins ----------

def coin_state(coin):
    """What the page of a members-only coin shows."""
    if coin not in coin_rules():
        forget_rules()
        if coin not in coin_rules():
            raise ChainError(f'{coin} does not exist on this network yet.')
    data, rule = coin_data(coin), str(call('getverifierstring', coin))
    holders = []
    for address, amount in list((call('listaddressesbyasset', coin) or {}).items())[:SHOWN_MEMBERS]:
        holders.append({
            'address': address, 'amount': Decimal(str(amount)), 'badges': badges_on([address]),
            'is_frozen': call('checkaddressrestriction', address, coin) is True,
        })
    return {
        'coin': coin, 'rule': rule, 'who': holder_rules.describe_rule(rule), 'supply': Decimal(str(data['amount'])),
        'units': int(data.get('units') or 0), 'can_make_more': bool(data.get('reissuable')),
        'is_paused': call('checkglobalrestriction', coin) is True, 'holders': holders,
        'rule_badges': holder_rules.rule_badges(rule), 'needs_all': '|' not in rule,
        'is_simple': rule == holder_rules.ANYONE or holder_rules.is_simple(rule),
        'change_cost': change_cost(), 'more_cost': to_amount(ISSUE_COSTS['reissue_restricted'][1]),
    }


def change_cost():
    """What Evrmore destroys for changing a rule without making more coins."""
    return to_amount(CHANGE_COST if tolls_work() else ISSUE_COSTS['reissue_restricted'][1])


def _reissue(user, coin, quantity, rule, summary):
    if not coin_data(coin).get('reissuable'):
        raise ChainError(f'{coin} was made so that nothing about it can change.')
    party = user_party(user)
    if holder_rules.rule_allows(rule, badges_on([party.change])) is False:
        # Evrmore checks the rule against the address that makes the change.
        raise ChainError(
            f'Your own address has to pass the rule too, so give yourself the badge first. '
            f'The coin would be for {holder_rules.describe_rule(rule)}.'
        )
    build = AtomicTransaction(party)
    build.reissue_asset(coin, party.change, quantity, owner=party, rule=rule)
    action = perform(user, 'coin_change', summary, build)
    forget_rules()
    return action


def change_rule(user, coin, badges, need_all):
    """Decide again who can receive a coin. People who have some keep it."""
    for badge in badges:
        if not call('getassetdata', badge):
            raise ChainError(f'The badge {badge} does not exist on this network.')
    try:
        rule = holder_rules.make_rule(badges, need_all)
    except ValueError as exc:
        raise ChainError(str(exc)) from exc
    if rule == str(call('getverifierstring', coin)):
        raise ChainError('That is the rule already.')
    return _reissue(user, coin, 0, rule, f'{coin} is now for {holder_rules.describe_rule(rule)}')


def make_more(user, coin, amount):
    amount = parse_amount(amount, coin)
    return _reissue(user, coin, amount, str(call('getverifierstring', coin)), f'Made {amount.normalize():f} more {coin}')


def freeze(user, coin, address=None, *, end=False):
    """Freeze a coin at one address, or everywhere without one."""
    party = user_party(user)
    build = AtomicTransaction(party)
    build.freeze(party, coin, [address] if address else None, end=end)
    if address:
        summary = f'{"Unfroze" if end else "Froze"} {coin} at {address}'
    else:
        summary = f'{"Resumed" if end else "Paused"} {coin} for everyone'
    return perform(user, 'coin_freeze', summary, build)
