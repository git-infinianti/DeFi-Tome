"""Replace a wallet whose keys may be known to someone else, and empty the old one."""

from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import Q
from django.utils import timezone
from hdwallet.entropies import BIP39Entropy

from API.models import MessageChannelPolicy
from DeFi.models import SwapOffer
from Listings.models import DecPokerAuditAuthority, DecPokerGameInstance, LimitOrder, MarketFillSettlement, SharedMarketTrade, StopLossOrder
from Lightning.models import BitcoinAddress, LightningListing, LightningPurchase, LightningSale, Payout
from Listings.fills import sync_order_balance_lock
from Poker.services import wallet_commitments as poker_commitments, wallet_receipts as poker_receipts
from Settings.networks import site_network
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET
from User.models import EvrmoreAuthenticationAddress

from .addresses import key_matches_address
from .holder_rules import HolderRefused
from .models import (
    RetiredWallet,
    RetiredWalletAddress,
    TrackedAssetHolding,
    UserWallet,
    WalletAddress,
)
from .rpc import (
    DUST_THRESHOLD_SATS,
    TransactionRejected,
    _amount_from_utxo,
    _asset_name_from_utxo,
    _build_input_entry,
    _estimate_signed_tx_size_bytes,
    _evr_output_value,
    _get_address_utxos,
    _is_evr_utxo,
    _mempool_spent_outpoints,
    _resolve_fee_satoshis,
    _satoshis_to_evr,
    _toll_outputs,
    create_raw_transaction,
    sign_raw_transaction,
    submit_signed_transaction,
    test_mempool_accept_signed_transaction,
)
from .wallet import Wallet


# Keeps one transaction far below the network's 100 kB relay limit.
MAX_INPUTS_PER_MOVE = 200
# Inputs kept free for coins, so that a wallet full of items can still pay its fee.
MIN_COIN_INPUTS = 20
SIGNED_INPUT_BYTES = 148


class WalletBusy(Exception):
    """The wallet still backs open trades, so it cannot be replaced yet."""


class NothingToMove(Exception):
    """The old wallets hold nothing that can be moved right now."""


def wallet_predates_key_protection(wallet):
    """True for wallets made while the app could still leak keys to nodes and labels."""
    protected_since = MigrationRecorder.Migration.objects.filter(
        app='Wallet', name='0021_encrypt_existing_secrets',
    ).values_list('applied', flat=True).first()
    return protected_since is not None and wallet.created_at < protected_since


def other_network(network):
    return NETWORK_TESTNET if network == NETWORK_MAINNET else NETWORK_MAINNET


def _waiting(user, network):
    """The offers and orders that someone can cancel themselves."""
    return (
        SwapOffer.objects.filter(initiator=user, status='pending', network_mode=network),
        LimitOrder.objects.filter(user=user, status__in=('pending', 'partial'), trading_pair__network_mode=network),
        StopLossOrder.objects.filter(user=user, status__in=('pending', 'triggered'), trading_pair__network_mode=network),
    )


def is_waiting(user, network):
    return any(found.exists() for found in _waiting(user, network))


def cancel_waiting(user, network):
    """Cancel offers and orders on a network the site is not on, whose pages can't be opened.

    Nothing goes to that network, so this works without its node and costs nothing.
    """
    from DeFi.message_channels import record_atomic_swap_stage_event
    with transaction.atomic():
        offers, orders, stops = (found.select_for_update() for found in _waiting(user, network))
        for offer in offers:
            offer.status = 'cancelled'
            offer.save(update_fields=['status', 'updated_at'])
            offer.funding_locks.filter(status='locked').update(status='released', released_at=timezone.now())
            record_atomic_swap_stage_event(
                offer, stage='swap_cancelled', actor_user=user,
                details={'reason': 'initiator_cancelled_swap'}, should_broadcast=False,
            )
        for order in orders:
            order.status = 'cancelled'
            order.save(update_fields=['status', 'updated_at'])
            sync_order_balance_lock(order)
        stops.update(status='cancelled')


def active_bitcoin_listings(user):
    """All live listings, including ones hidden by the current network."""
    return LightningListing.objects.filter(seller=user, status=LightningListing.STATUS_ACTIVE)


def end_bitcoin_listings(user):
    """Take down the user's offers across both networks, without sending any money.

    Open sales still settle and the ordinary background worker returns held items.
    """
    return active_bitcoin_listings(user).update(
        status=LightningListing.STATUS_ENDED,
        ended_reason='Ended to replace wallet',
        updated_at=timezone.now(),
    )


def recoverable_poker_receipts(user):
    """Incoming payments whose destination will survive a wallet replacement."""
    receipts = poker_receipts(user)
    if not receipts:
        return set()
    # Every stored address is retained when replacing the wallet. Replacement
    # verifies or reconstructs its key before committing, otherwise it rolls back.
    known = set(WalletAddress.objects.filter(wallet__user=user).values_list('network_mode', 'address'))
    known.update(RetiredWalletAddress.objects.filter(wallet__user=user).values_list('network_mode', 'address'))
    wallet = UserWallet.objects.filter(user=user).first()
    if wallet:
        for network, _label in WalletAddress.NETWORK_MODE_CHOICES:
            if any(mode == network and address and (mode, address) not in known for mode, address in receipts):
                known.add((network, Wallet(wallet.entropy, wallet.passphrase, network_mode=network).get_address(0)))
    return {(network, address) for network, address in receipts & known if address}


def wallet_commitments(user, *, allow_old_receipts=False):
    """Describe what still relies on the user's current wallet, in plain words."""
    commitments = []
    network = site_network()
    offers, orders, stops = _waiting(user, network)
    if is_waiting(user, other_network(network)):
        commitments.append(f'Cancel your offers and orders that wait on {other_network(network).title()}.')
    if offers.exists():
        commitments.append('Cancel your open swap offers.')
    if SwapOffer.objects.filter(
        Q(initiator=user) | Q(counterparty=user), status__in=('settling', 'accepted'),
    ).exists() or MarketFillSettlement.objects.filter(
        Q(buyer=user) | Q(seller=user), status__in=MarketFillSettlement.OPEN_STATUSES,
    ).exists() or LightningSale.objects.filter(
        listing__seller=user, status__in=LightningSale.OPEN_STATUSES,
    ).exists() or LightningPurchase.objects.filter(
        buyer=user, status__in=LightningPurchase.OPEN_STATUSES,
    ).exists() or SharedMarketTrade.objects.filter(user=user, status=SharedMarketTrade.STATUS_ASKED).exists():
        commitments.append('Wait for your trades in progress to finish.')
    if Payout.objects.filter(user=user, status__in=Payout.OPEN_STATUSES).exists():
        commitments.append('Wait until the bitcoin from your sales has been sent to your address.')
    if active_bitcoin_listings(user).exists():
        commitments.append('End what you have for sale for bitcoin.')
    if orders.exists() or stops.exists():
        commitments.append('Cancel your open market orders.')
    if DecPokerGameInstance.objects.filter(vault_profile__wallet__user=user).exists():
        commitments.append('This wallet pays out poker games, so it cannot be replaced here.')
    commitments.extend(poker_commitments(
        user, retained_addresses=recoverable_poker_receipts(user) if allow_old_receipts else (),
    ))
    return commitments


def replacement_side_effects(user):
    """Things that keep working only after the user has done something, in plain words."""
    effects = []
    if recoverable_poker_receipts(user):
        effects.append(
            'A poker refund or prize may still arrive at your old wallet. '
            'If its recovery words were exposed, someone else could spend that payment. '
            'Return here as soon as it arrives to move it to the new wallet.'
        )
    if MessageChannelPolicy.objects.filter(
        Q(owner_account=user) | Q(manager_account=user), status='active',
    ).exists():
        effects.append(
            'Your wallet signs the message channel that swaps rely on. Nobody can swap until '
            'you have moved everything and the network has confirmed it.'
        )
    if DecPokerAuditAuthority.objects.filter(
        authority_address__in=WalletAddress.objects.filter(wallet__user=user).values('address'),
    ).exists():
        effects.append('Your address checks the poker games. Set that up again with your new address.')
    for bitcoin in BitcoinAddress.objects.filter(user=user, sats__gt=0).order_by('network_mode'):
        kind = 'sats of real bitcoin' if bitcoin.network_mode == NETWORK_MAINNET else 'test sats'
        effects.append(
            f'Your bitcoin address on {bitcoin.network_mode.title()} changes too. Send away the {bitcoin.sats:,} {kind} '
            'on it first, or you can only reach them with your old recovery words.'
        )
    return effects


def replace_wallet(user, passphrase='', *, allow_old_receipts=False):
    """Give the user a wallet with new keys and keep the old one for emptying."""
    with transaction.atomic():
        wallet = UserWallet.objects.select_for_update().get(user=user)
        commitments = wallet_commitments(user, allow_old_receipts=allow_old_receipts)
        if commitments:
            raise WalletBusy(' '.join(commitments))

        retired = RetiredWallet.objects.create(
            user=user,
            name=wallet.name,
            entropy=wallet.entropy,
            passphrase=wallet.passphrase,
            wallet_created_at=wallet.created_at,
        )
        for record in _addresses_to_retire(wallet):
            RetiredWalletAddress.objects.get_or_create(
                wallet=retired,
                network_mode=record['network_mode'],
                address=record['address'],
                defaults={'wif': record['wif']},
            )

        # Whoever has the old keys could also sign in with them.
        EvrmoreAuthenticationAddress.objects.filter(
            user=user, address__in=retired.addresses.values('address'),
        ).delete()
        TrackedAssetHolding.objects.filter(user=user).delete()
        BitcoinAddress.objects.filter(user=user).delete()
        wallet.addresses.all().delete()

        wallet.entropy = BIP39Entropy.generate(128)
        wallet.passphrase = passphrase
        wallet.created_at = timezone.now()
        for name in ('evr_liquidity', 'evr_liquidity_mainnet', 'evr_liquidity_testnet'):
            setattr(wallet, name, Decimal('0'))
        for name in ('last_balance_update', 'last_balance_update_mainnet', 'last_balance_update_testnet'):
            setattr(wallet, name, None)
        wallet.save()
    return retired


def _addresses_to_retire(wallet):
    records = []
    for network_mode, _label in WalletAddress.NETWORK_MODE_CHOICES:
        keys = Wallet(wallet.entropy, wallet.passphrase, network_mode=network_mode)
        # The first address counts even if the app never stored it: people can derive it.
        records.append({'network_mode': network_mode, 'address': keys.get_address(0), 'wif': keys.get_wif(0)})
        for stored in wallet.addresses.filter(network_mode=network_mode):
            records.append({
                'network_mode': network_mode,
                'address': stored.address,
                'wif': _key_for(stored, keys),
            })
    return records


def _key_for(stored, keys):
    # Older versions stored some addresses next to a key that belongs to another one.
    if key_matches_address(stored.wif, stored.address):
        return stored.wif
    try:
        return keys.get_wif_for_address(stored.address)
    except ValueError as exc:
        raise WalletBusy(
            f'The key for {stored.address} could not be found. Ask the person who runs this site.'
        ) from exc


@dataclass
class OldWalletContents:
    """Spendable coins and items at a user's retired addresses on one network."""

    coins: list = field(default_factory=list)
    assets: dict = field(default_factory=dict)
    wifs: dict = field(default_factory=dict)
    waiting: bool = False

    @property
    def evr(self):
        return _satoshis_to_evr(sum(int(utxo['satoshis']) for utxo in self.coins))

    @property
    def asset_totals(self):
        return {name: _asset_total(utxos) for name, utxos in sorted(self.assets.items())}

    @property
    def is_empty(self):
        return not self.coins and not self.assets


def _asset_total(utxos):
    return sum((Decimal(str(_amount_from_utxo(utxo))) for utxo in utxos), Decimal('0'))


def _outpoint(utxo):
    entry = _build_input_entry(utxo)
    return entry['txid'], entry['vout']


def read_old_wallets(user, network_mode):
    contents = OldWalletContents()
    records = RetiredWalletAddress.objects.filter(wallet__user=user, network_mode=network_mode)
    spent = _mempool_spent_outpoints() if records else set()
    for record in records:
        contents.wifs[record.address] = record.wif
        # '*' means every asset but leaves out EVR, which is the default answer.
        for utxo in [
            *_get_address_utxos(record.address),
            *_get_address_utxos(record.address, asset_name='*'),
        ]:
            if int(utxo.get('satoshis', 0)) <= 0:
                continue
            if _outpoint(utxo) in spent:
                contents.waiting = True
            elif _is_evr_utxo(utxo):
                contents.coins.append({**utxo, 'address': record.address})
            else:
                contents.assets.setdefault(_asset_name_from_utxo(utxo), []).append(
                    {**utxo, 'address': record.address}
                )
    return contents


def _transfer_output(destination, asset_name, satoshis):
    return {destination: {'transfer': {asset_name: float(Decimal(satoshis) / Decimal(10 ** 8))}}}


def _asset_outputs(destination, asset_name, utxos):
    """Outputs worth exactly the inputs. Large amounts are split to survive JSON floats."""
    total = sum(int(utxo['satoshis']) for utxo in utxos)
    fraction = total % 10 ** 8
    if total < 10 ** 15 or not fraction:
        return [_transfer_output(destination, asset_name, total)]
    return [
        _transfer_output(destination, asset_name, total - fraction),
        _transfer_output(destination, asset_name, fraction),
    ]


def _build_signed_move(contents, asset_names, coins, destination, destination_wif):
    """Sign one transaction that sends the given assets and coins to the new address."""
    utxos = [utxo for name in asset_names for utxo in contents.assets[name]] + list(coins)
    outputs = [
        output
        for name in asset_names
        for output in _asset_outputs(destination, name, contents.assets[name])
    ]
    tolls, toll = _toll_outputs(*(
        (name, _satoshis_to_evr(sum(int(utxo['satoshis']) for utxo in utxos_)), utxos_[0]['address'], destination)
        for name in asset_names for utxos_ in [contents.assets[name]]
    ))
    outputs += tolls
    # The new wallet can pay the fee when the old one holds items but no coins.
    helpers = None
    fee = _resolve_fee_satoshis(None, max(len(utxos), 1), len(outputs) + 1)
    while True:
        total = sum(int(utxo['satoshis']) for utxo in utxos if _is_evr_utxo(utxo))
        change = total - fee - toll
        if change < 0 or (not outputs and change < DUST_THRESHOLD_SATS):
            if not outputs:
                raise NothingToMove('What is left is worth less than the network fee.')
            if helpers is None:
                spent = _mempool_spent_outpoints()
                helpers = sorted(
                    (utxo for utxo in _get_address_utxos(destination) if _outpoint(utxo) not in spent),
                    key=lambda utxo: int(utxo['satoshis']),
                )
            if not helpers:
                raise ValueError('There is not enough EVR for the network fee. Add a little EVR to your new wallet.')
            utxos.append({**helpers.pop(), 'address': destination})
            continue

        all_outputs = list(outputs)
        if change >= DUST_THRESHOLD_SATS:
            all_outputs.append({destination: _evr_output_value(_satoshis_to_evr(change))})
        raw_tx = create_raw_transaction([_build_input_entry(utxo) for utxo in utxos], all_outputs)
        needed = _resolve_fee_satoshis(
            None, len(utxos), len(all_outputs),
            tx_size_bytes=_estimate_signed_tx_size_bytes(raw_tx, len(utxos)),
        )
        if needed <= fee:
            break
        fee = needed

    wifs = {**contents.wifs, destination: destination_wif}
    return sign_raw_transaction(raw_tx, wif_keys=[wifs[address] for address in {u['address'] for u in utxos}])


def _choose_move(contents):
    """Pick whole assets first, then coins, up to the input limit."""
    asset_names, room = [], MAX_INPUTS_PER_MOVE - MIN_COIN_INPUTS
    for name, utxos in sorted(contents.assets.items(), key=lambda item: len(item[1])):
        if len(utxos) > room:
            # A single asset spread over very many inputs is moved in portions.
            if asset_names:
                break
            contents.assets[name] = utxos[:room]
        asset_names.append(name)
        room -= len(contents.assets[name])
        if room <= 0:
            break
    coins = sorted(contents.coins, key=lambda utxo: int(utxo['satoshis']), reverse=True)
    # Coins worth less than the fee for including them would only shrink the total.
    input_fee = _resolve_fee_satoshis(None, 1, 0, tx_size_bytes=SIGNED_INPUT_BYTES)
    worthwhile = [utxo for utxo in coins if int(utxo['satoshis']) > input_fee]
    return asset_names, worthwhile[:room + MIN_COIN_INPUTS]


def move_old_wallets(user, network_mode, destination, destination_wif):
    """Send everything in the user's old wallets to their new address.

    Returns (txid, names of assets the network would not let move).
    """
    contents = read_old_wallets(user, network_mode)
    if contents.is_empty:
        if contents.waiting:
            raise NothingToMove('A move is already on its way. Wait for it to confirm.')
        raise NothingToMove('Your old wallets are empty.')

    asset_names, coins = _choose_move(contents)
    if not asset_names and not coins:
        raise NothingToMove('What is left is worth less than the network fee.')
    refused = []
    try:
        signed = _build_signed_move(contents, asset_names, coins, destination, destination_wif)
        test_mempool_accept_signed_transaction(signed)
    except (TransactionRejected, HolderRefused):
        # One restricted or tolled asset would otherwise hold everything else back.
        for name in asset_names:
            try:
                test_mempool_accept_signed_transaction(
                    _build_signed_move(contents, [name], coins, destination, destination_wif)
                )
            except (TransactionRejected, HolderRefused):
                refused.append(name)
        if not refused:
            raise
        asset_names = [name for name in asset_names if name not in refused]
        if not asset_names and not coins:
            raise NothingToMove(f'The network does not allow moving {", ".join(refused)}.') from None
        signed = _build_signed_move(contents, asset_names, coins, destination, destination_wif)

    return submit_signed_transaction(signed), refused
