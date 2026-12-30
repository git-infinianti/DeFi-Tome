"""Closing the tables of the retired dealer game: what is left in their vaults, and sending it back.

An admin made a table with coins of their own, which went into the vault of that table. Part of
every bet went there too. Nothing leaves a vault by itself: an admin presses a button per table,
and everything that no player can still win goes to the admin who made the table.
"""
from decimal import Decimal

from django.db.models import Q, Sum

from API.models import MessageChannelPolicy
from Practice.actions import perform
from Practice.chain import (
    EVR,
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    Party,
    PracticeError,
    spendable_outputs,
    to_amount,
    user_party,
)
from Practice.models import ChainAction
from Tome.rpc_client import get_current_network_mode
from Wallet.models import WalletProfile
from Wallet.rpc import _resolve_fee_satoshis

from .dec_hands import reserved_rewards
from .dec_service import _primary_address_and_wif, _wallet_for
from .models import DecPokerGameInstance, DecPokerHand

KIND_RETURN = 'dealer_return'


def owed_prizes(instance):
    """What the vault has to keep: prizes of open hands, and of hands that a person has to check."""
    unmeasured = DecPokerHand.objects.filter(
        game_instance_id=instance.pk, reserved_reward=0,
        settlement_status=DecPokerHand.SETTLEMENT_STATUS_RECONCILIATION_REQUIRED,
    ).aggregate(total=Sum('reward_amount'))['total']
    # Hands from before the game kept a reserve only say what they would pay.
    return reserved_rewards(instance) + (unmeasured or Decimal(0))


def _has_own_vault(instance):
    """Whether all EVR at the vault's address came from this table's bets, and none of it is the site's own."""
    record = instance.vault_profile.address
    if WalletProfile.objects.filter(address=record, is_main=True).exists():
        return False
    # The first address of a wallet also signs what its owner publishes, and may hold EVR for that.
    owner = record.wallet.user_id
    if record.index == 0 and MessageChannelPolicy.objects.filter(Q(owner_account=owner) | Q(manager_account=owner)).exists():
        return False
    return not DecPokerGameInstance.objects.filter(vault_profile__address=record).exclude(pk=instance.pk).exists()


def leftovers(instance):
    """What can go back now: the prize coin and EVR, the coins kept for players and the network fee."""
    address = instance.vault_profile.address.address
    amounts, count = {EVR: Decimal(0)}, 0
    for coin in (instance.reward_asset_name, EVR) if _has_own_vault(instance) else (instance.reward_asset_name,):
        # One transaction takes this many payments. What is more waits for the next one.
        outputs = spendable_outputs([address], coin)[:MAX_INPUTS_PER_COIN]
        amounts[coin] = to_amount(sum(output.sats for output in outputs))
        count += len(outputs)
    owed = owed_prizes(instance)
    coins = max(amounts[instance.reward_asset_name] - owed, Decimal(0))
    return {
        'coins': coins,
        'evr': amounts[EVR],
        'owed': owed,
        'any': bool(coins or amounts[EVR]),
        'fee': to_amount(_resolve_fee_satoshis(None, count + 1, 4)),
    }


def send_back(user, instance):
    """Send what is left to the admin who made the table. The admin who asks pays the network fee."""
    network = get_current_network_mode()
    if instance.network_mode != network:
        raise PracticeError(f'This table belongs to {instance.network_mode}, and the site is on another network now.')
    left = leftovers(instance)
    if not left['any']:
        raise PracticeError('Nothing is left in this vault that can go back.')
    vault = _vault_party(instance)
    try:
        target, _wif = _primary_address_and_wif(instance.creator, network)
    except ValueError as exc:
        raise PracticeError(f'{instance.creator.username} has no wallet to send this to.') from exc
    build = AtomicTransaction(user_party(user))
    sent = {instance.reward_asset_name: left['coins'], EVR: left['evr']}
    for coin, amount in sent.items():
        if amount:
            build.move(vault, target, coin, amount)
    return perform(
        user, KIND_RETURN, f'Sent what was left at {instance.title} back to {instance.creator.username}', build,
        details={'instance': instance.pk, 'to': target, 'sent': {coin: str(amount) for coin, amount in sent.items() if amount}},
    )


def _vault_party(instance):
    record = instance.vault_profile.address
    wif = str(record.wif or '').strip() or _wallet_for(
        instance.vault_profile.wallet, instance.network_mode,
    ).get_wif_for_address(record.address)
    return Party(keys={record.address: wif}, change=record.address)


def returns_of(instances):
    """What was sent back already, as {table: [actions]}, newest first."""
    found = {}
    for action in ChainAction.objects.here().filter(kind=KIND_RETURN).exclude(status=ChainAction.STATUS_FAILED):
        found.setdefault(action.details.get('instance'), []).append(action)
    return {instance.pk: found.get(instance.pk, []) for instance in instances}
