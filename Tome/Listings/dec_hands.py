"""Play one hand of the dealer game: deal, choose, settle.

A hand moves through these steps, each saved before the next one starts:

    accepted         the hand is recorded and its bet is being paid
    awaiting_choice  the bet is paid and the player sees two cards
    settling         the choice is fixed; a second bet or the prize may be moving
    settled          final

A payment that the network clearly refused can be tried again. A payment whose
outcome is unknown never is: the hand waits as reconciliation_required for a person.

Until a hand is revealed its seed stays in server_seed_secret. Nothing may show that
field, and dealer_cards and result stay empty until then.
"""

import logging
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from API.models import MessageChannelPolicy
from Casino.limits import check_spend, release_spend
from Tome.rpc_client import get_current_network_mode, using_network_mode
from Wallet.rpc import (
    RPC,
    TRANSACTION_ABSENT,
    BroadcastUncertain,
    InsufficientFeeBalance,
    create_raw_asset_transfer_transaction,
    lookup_transaction,
    require_evr_with_fees,
    sign_and_broadcast_raw_transaction,
)

from . import dec_rules
from .dec_display import PRIZE_NEEDS_EVR
from .dec_payments import build_evr_payment
from .dec_service import (
    DEC_CHOICE_SECONDS,
    DEC_INTERRUPTED_AFTER,
    DEC_PRIZE_CONFIRMATION_TIME,
    DEC_PRIZE_RETRY_AFTER,
    DEC_REQUIRED_STAGES,
    _active_dec_policy,
    _append_dec_poker_ledger_entry,
    _claim_dec_poker_hand_slot,
    _decimal_string,
    _ensure_instance_fairness_material,
    _hand_prize,
    _new_server_seed,
    _normalize_client_seed,
    _normalize_dec_poker_idempotency_key,
    _normalize_network_mode,
    _normalize_positive_amount,
    _pause_instance_for_insufficient_reward_reserve,
    _payout_policy_snapshot,
    _primary_address_and_wif,
    _sha256_hex,
    _wallet_for,
    broadcast_dec_stage,
    dec_poker_maximum_wager,
    ensure_dec_poker_payout_policy,
)
from .models import DecPokerGameInstance, DecPokerHand, DecPokerPayoutLedgerEntry


logger = logging.getLogger(__name__)

# How long a sent prize is watched, in case the network loses it.
DEC_PRIZE_WATCH_TIME = timedelta(days=3)

OPEN_HAND_MESSAGE = "You already have a hand at this table. Finish it before you deal again."


# ---------- Payments ----------


def _send(transaction_data, wif_keys):
    raw_tx = str((transaction_data or {}).get("raw_tx") or "").strip()
    if not raw_tx:
        raise ValueError("The payment could not be prepared.")
    txid = str(sign_and_broadcast_raw_transaction(raw_tx, wif_keys=wif_keys) or "").strip()
    if not txid:
        raise BroadcastUncertain("The network did not confirm that it received the payment.")
    return txid


def _wager_split(instance, amount):
    """Divide a bet between the site and the table's vault. Returns outputs and both parts."""
    treasury = (amount * Decimal(instance.wager_treasury_bps) / Decimal(10000)).quantize(Decimal("0.00000001"))
    vault = amount - treasury
    vault_address = instance.vault_profile.address.address
    outputs = {}
    for address, part in ((instance.system_fee_address, treasury), (vault_address, vault)):
        if part > 0:
            outputs[address] = outputs.get(address, Decimal("0")) + part
    return outputs, {
        "treasury_amount_evr": _decimal_string(treasury),
        "vault_amount_evr": _decimal_string(vault),
    }


def _pay_wager(instance, player, amount):
    outputs, _parts = _wager_split(instance, amount)
    with using_network_mode(instance.network_mode):
        address, wif = _primary_address_and_wif(player, instance.network_mode)
        return _send(build_evr_payment(address, outputs), [wif])


def _require_player_evr(instance, player, bet, transactions):
    """Refuse a bet that would leave the player unable to pay this many network fees."""
    with using_network_mode(instance.network_mode):
        address, _wif = _primary_address_and_wif(player, instance.network_mode)
        try:
            require_evr_with_fees(address, bet, transactions)
        except InsufficientFeeBalance as exc:
            raise ValueError(str(exc)) from exc


def _confirmations(txid):
    """How many blocks a payment is in, or 0 while that can't be told."""
    try:
        return int(RPC.getrawtransaction(txid, True).get("confirmations") or 0)
    except Exception:
        return 0


def _waiting_bets(hand):
    """The bets of a hand that are not in a block yet."""
    return [txid for txid in (hand.spend_txid, hand.double_txid) if txid and not _confirmations(txid)]


def _depends_on(payment, bets):
    """Whether a payment can only happen if these bets do, because it spends their change."""
    spent = {str(item["txid"]) for item in payment["inputs"]}
    for txid in reversed(bets):
        if txid not in spent:
            return False
        spent |= {str(item.get("txid")) for item in RPC.getrawtransaction(txid, True)["vin"]}
    return True


def _send_prize(hand):
    """Send the prize. Until a bet is in a block, the prize spends its change, so neither happens alone."""
    instance, player, amount = hand.game_instance, hand.player, hand.reward_amount
    vault = instance.vault_profile.address
    with using_network_mode(instance.network_mode):
        player_address, player_wif = _primary_address_and_wif(player, instance.network_mode)
        vault_wif = str(vault.wif or "").strip()
        if not vault_wif:
            vault_wif = _wallet_for(
                instance.vault_profile.wallet, instance.network_mode,
            ).get_wif_for_address(vault.address)
        bets = _waiting_bets(hand)
        payment = create_raw_asset_transfer_transaction(
            from_address=vault.address,
            to_address=player_address,
            asset_name=instance.reward_asset_name,
            asset_quantity=amount,
            # Two prizes in the same block would otherwise block each other.
            chain_unconfirmed=True,
            # Players cover their own network fees, also for being paid.
            fee_address=player_address,
            spend_from=bets,
        )
        if bets and not _depends_on(payment, bets):
            raise ValueError("Your prize is sent once your bet is in a block, in about a minute.")
        return _send(payment, [vault_wif, player_wif])


# ---------- Vault reserve ----------


def reserved_rewards(instance):
    """Reward tokens that open, unpaid and just-paid hands still need from the vault."""
    waiting = Q(settlement_status__in=(
        DecPokerHand.SETTLEMENT_STATUS_ACCEPTED,
        DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE,
        DecPokerHand.SETTLEMENT_STATUS_SETTLING,
        DecPokerHand.SETTLEMENT_STATUS_RECONCILIATION_REQUIRED,
    ))
    just_paid = Q(
        settlement_status=DecPokerHand.SETTLEMENT_STATUS_SETTLED,
        settled_at__gt=timezone.now() - DEC_PRIZE_CONFIRMATION_TIME,
    )
    total = DecPokerHand.objects.filter(waiting | just_paid, game_instance_id=instance.pk).aggregate(
        total=Sum("reserved_reward"),
    )["total"]
    return total or Decimal("0")


def _largest_prize(instance, wager):
    return dec_rules.largest_prize(
        instance.reward_per_win, instance.entry_fee_evr, wager, instance.reward_asset_units,
    )


def _require_free_reserve(instance, balance, wager):
    if balance - reserved_rewards(instance) < _largest_prize(instance, wager):
        raise ValueError(
            "This table's vault can't cover the biggest prize for that bet right now. "
            "Try a smaller bet, or wait until other hands have finished."
        )


# ---------- Deal ----------


def _playable_wager(instance, wager_evr):
    try:
        wager = _normalize_positive_amount(
            instance.entry_fee_evr if wager_evr is None else wager_evr,
            field_label="Your bet",
            decimal_places=8,
        )
    except InvalidOperation as exc:
        raise ValueError("Your bet is too large.") from exc
    if wager < instance.entry_fee_evr:
        raise ValueError(f"The smallest bet at this table is {instance.entry_fee_evr.normalize():f} EVR.")
    maximum = dec_poker_maximum_wager(instance)
    if wager > maximum:
        raise ValueError(f"The biggest bet at this table is {maximum.normalize():f} EVR.")
    return wager


def open_hand_for(player, instance):
    """The player's hand that still needs a choice, or None."""
    return DecPokerHand.objects.filter(
        player=player,
        game_instance=instance,
        settlement_status=DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE,
    ).select_related("game_instance").first()


def deal_dec_poker_hand(player, instance, wager_evr=None, client_seed=None, idempotency_key=None):
    """Take the bet and deal. Returns a hand that awaits the player's choice."""
    if instance.reconciliation_status == DecPokerGameInstance.RECONCILIATION_STATUS_REJECTED:
        raise ValueError("This game instance was rejected during channel reconciliation.")
    if not instance.is_active or instance.status != DecPokerGameInstance.STATUS_ACTIVE:
        raise ValueError("This game instance is not active.")
    if not instance.profile_tag_asset_name or not instance.profile_tag_txid:
        raise ValueError("This game instance is missing a verified RIP10 vault profile and cannot accept play.")

    key = _normalize_dec_poker_idempotency_key(idempotency_key)
    existing = DecPokerHand.objects.filter(game_instance=instance, player=player, idempotency_key=key).first()
    if existing is not None:
        if existing.settlement_status in (
            DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE,
            DecPokerHand.SETTLEMENT_STATUS_SETTLING,
            DecPokerHand.SETTLEMENT_STATUS_SETTLED,
        ):
            return existing
        raise ValueError(
            "This wager request already exists and requires settlement reconciliation before it can be retried."
        )

    wager = _playable_wager(instance, wager_evr)
    normalized_client_seed = _normalize_client_seed(client_seed)
    network_mode = _normalize_network_mode(instance.network_mode)
    if network_mode != get_current_network_mode():
        raise ValueError("This table is on the other network, so nobody can deal here now.")
    channel_policy = _active_dec_policy(network_mode, required_stages=DEC_REQUIRED_STAGES)
    if channel_policy is None:
        raise ValueError("A verified shared DEC messaging channel is required before playing.")
    if isinstance(channel_policy, MessageChannelPolicy) and instance.channel_policy_id != channel_policy.id:
        instance.channel_policy = channel_policy
        instance.save(update_fields=["channel_policy", "updated_at"])

    finish_waiting_hands(instance)
    if DecPokerHand.objects.filter(game_instance=instance, player=player).exclude(server_seed_secret="").exists():
        raise ValueError(OPEN_HAND_MESSAGE)
    # The bet, the prize and two public records of the hand.
    _require_player_evr(instance, player, wager, transactions=4)
    reservation = check_spend(player, wager)
    try:
        hand, wager_parts = _record_new_hand(player, instance, wager, normalized_client_seed, key)
    finally:
        # From here on the recorded hand is what counts against the player's limit.
        release_spend(reservation)
    return _pay_for_deal(hand, wager_parts)


def _record_new_hand(player, instance, wager, client_seed, key):
    """Reserve the prize, claim the table and deal from its seed. Nothing is paid yet."""
    with using_network_mode(instance.network_mode):
        # The table closes only when it can't even cover the smallest bet.
        balance = _pause_instance_for_insufficient_reward_reserve(
            instance, _largest_prize(instance, instance.entry_fee_evr),
        )
    _require_free_reserve(instance, balance, wager)

    instance = _claim_dec_poker_hand_slot(instance)
    payout_policy = ensure_dec_poker_payout_policy(instance)
    _ensure_instance_fairness_material(instance)
    _outputs, wager_parts = _wager_split(instance, wager)

    server_seed = str(instance.active_server_seed_secret)
    nonce = int(instance.next_hand_nonce or 1)
    opening_cards = dec_rules.opening_cards(server_seed, client_seed, nonce)
    try:
        with transaction.atomic():
            # This seed belongs to this hand from now on, whatever happens to the payment.
            next_seed = _new_server_seed()
            instance.active_server_seed_secret = next_seed
            instance.active_server_seed_hash = _sha256_hex(next_seed)
            instance.next_hand_nonce = nonce + 1
            instance.save(update_fields=[
                "active_server_seed_secret", "active_server_seed_hash", "next_hand_nonce", "updated_at",
            ])
            _require_free_reserve(instance, balance, wager)
            hand = DecPokerHand.objects.create(
                game_instance=instance,
                player=player,
                payout_policy=payout_policy,
                payout_policy_version=payout_policy.version,
                payout_policy_hash=payout_policy.policy_hash,
                payout_policy_snapshot=_payout_policy_snapshot(payout_policy),
                idempotency_key=key,
                settlement_status=DecPokerHand.SETTLEMENT_STATUS_ACCEPTED,
                wager_evr=wager,
                opening_wager_evr=wager,
                reserved_reward=_largest_prize(instance, wager),
                dealt_cards=opening_cards,
                player_cards=opening_cards,
                outcome_detail={
                    "rule_version": dec_rules.RULE_VERSION_2,
                    "house_rule": payout_policy.house_rule,
                },
                client_seed=client_seed,
                server_seed_hash=_sha256_hex(server_seed),
                server_seed_secret=server_seed,
                fairness_nonce=nonce,
                fairness_digest=_sha256_hex(f"{server_seed}:{client_seed}:{nonce}"),
                last_step_at=timezone.now(),
            )
            _append_dec_poker_ledger_entry(
                hand, payout_policy, DecPokerPayoutLedgerEntry.EVENT_WAGER_ACCEPTED,
                currency="EVR", stake_amount=wager, event_data=wager_parts,
            )
    except IntegrityError as exc:
        raise ValueError(OPEN_HAND_MESSAGE) from exc
    return hand, wager_parts


def _pay_for_deal(hand, wager_parts):
    """Pay the bet of a hand that was just recorded, and let the player choose."""
    player, wager = hand.player, hand.wager_evr
    instance, payout_policy = hand.game_instance, hand.payout_policy
    try:
        txid = _pay_wager(instance, player, wager)
    except BroadcastUncertain as exc:
        hand.spend_txid = exc.txid
        _hold_for_a_person(hand, f"The outcome of the bet payment is unknown: {exc}")
        raise ValueError(
            "We couldn't confirm whether your bet was paid, so this hand is on hold. "
            "It won't be paid again automatically."
        ) from exc
    except Exception as exc:
        _reveal(hand, dec_rules.CHOICE_STAND)
        hand.reward_amount = Decimal("0")
        hand.reserved_reward = Decimal("0")
        hand.settlement_status = DecPokerHand.SETTLEMENT_STATUS_FAILED
        hand.settlement_error = str(exc)
        hand.save()
        raise ValueError(f"Your bet was not paid, so no hand was played. {exc}") from exc

    now = timezone.now()
    hand.spend_txid = txid
    hand.settlement_status = DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE
    hand.last_step_at = now
    hand.choose_by = now + timedelta(seconds=DEC_CHOICE_SECONDS)
    hand.save(update_fields=["spend_txid", "settlement_status", "last_step_at", "choose_by"])
    try:
        _append_dec_poker_ledger_entry(
            hand, payout_policy, DecPokerPayoutLedgerEntry.EVENT_WAGER_SPEND_SETTLED,
            currency="EVR", stake_amount=wager, balance_delta=-wager, external_txid=txid,
            event_data=wager_parts,
        )
    except Exception as exc:
        _hold_for_a_person(hand, f"The bet was paid but could not be recorded: {exc}")
        raise ValueError(
            "Your bet was paid, but the hand could not be recorded. It is on hold until someone has checked it."
        ) from exc
    return hand


# ---------- Choose ----------


def choose_dec_poker_hand(hand, choice, swap_index=None):
    """Fix the player's choice and finish the hand. Repeating a choice changes nothing."""
    if choice not in dec_rules.CHOICES:
        raise ValueError("Choose to stand, swap a card or double.")
    if choice != dec_rules.CHOICE_SWAP:
        swap_index = None
    elif swap_index not in (0, 1):
        raise ValueError("Choose which of your two cards to swap.")

    if hand.choose_by is not None and hand.choose_by <= timezone.now():
        return _choose(hand, dec_rules.CHOICE_STAND, None, automatically=True)
    if choice == dec_rules.CHOICE_DOUBLE and _is_waiting(hand):
        _require_player_evr(hand.game_instance, hand.player, hand.opening_wager_evr, transactions=4)
        with using_network_mode(hand.game_instance.network_mode):
            reservation = check_spend(hand.player, hand.opening_wager_evr)
        try:
            return _choose(hand, choice, swap_index, automatically=False)
        finally:
            release_spend(reservation)
    return _choose(hand, choice, swap_index, automatically=False)


def _is_waiting(hand):
    return hand.settlement_status == DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE


def _choose(hand, choice, swap_index, *, automatically):
    doubling = choice == dec_rules.CHOICE_DOUBLE
    with transaction.atomic():
        now = timezone.now()
        # Only one request can move the hand on, however many arrive together.
        claimed = DecPokerHand.objects.filter(
            pk=hand.pk, settlement_status=DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE,
        ).update(
            settlement_status=DecPokerHand.SETTLEMENT_STATUS_SETTLING,
            choice=choice,
            swapped_index=swap_index,
            chosen_automatically=automatically,
            double_status=DecPokerHand.PAYMENT_SENDING if doubling else "",
            last_step_at=now,
        )
        hand = _reload(hand)
        if not claimed:
            return hand
        _append_dec_poker_ledger_entry(
            hand, hand.payout_policy, DecPokerPayoutLedgerEntry.EVENT_CHOICE_MADE,
            currency="EVR",
            stake_amount=hand.opening_wager_evr if doubling else Decimal("0"),
            event_data={"choice": choice, "swapped_index": swap_index, "automatic": automatically},
        )
    if doubling and not _pay_second_bet(hand):
        return hand
    return _finish(hand)


def _reload(hand):
    return DecPokerHand.objects.select_related(
        "player", "payout_policy", "game_instance__vault_profile__address", "game_instance__vault_profile__wallet",
    ).get(pk=hand.pk)


def _pay_second_bet(hand):
    """Pay for a double. Returns False when the hand has to wait for a person."""
    instance, bet = hand.game_instance, hand.opening_wager_evr
    _outputs, parts = _wager_split(instance, bet)
    try:
        txid = _pay_wager(instance, hand.player, bet)
    except BroadcastUncertain as exc:
        hand.double_status = DecPokerHand.PAYMENT_UNCERTAIN
        hand.double_txid = exc.txid
        hand.wager_evr = bet * 2
        _hold_for_a_person(hand, f"The outcome of the second bet is unknown: {exc}")
        return False
    except Exception as exc:
        # Nothing was paid, so the player keeps the hand they already paid for.
        hand.choice = dec_rules.CHOICE_STAND
        hand.double_status = DecPokerHand.PAYMENT_FAILED
        hand.outcome_detail = {**hand.outcome_detail, "double_error": str(exc)}
        hand.last_step_at = timezone.now()
        hand.save(update_fields=["choice", "double_status", "outcome_detail", "last_step_at"])
        return True

    hand.double_txid = txid
    hand.double_status = DecPokerHand.PAYMENT_SENT
    hand.wager_evr = bet * 2
    hand.last_step_at = timezone.now()
    hand.save(update_fields=["double_txid", "double_status", "wager_evr", "last_step_at"])
    return True


# ---------- Settle ----------


def _reveal(hand, choice=None, swap_index=None):
    """Turn the hidden cards over on this object. The caller saves it."""
    if choice is not None:
        hand.choice, hand.swapped_index = choice, swap_index
    outcome = dec_rules.play_out(
        hand.server_seed_secret, hand.client_seed, hand.fairness_nonce, hand.choice, hand.swapped_index,
    )
    hand.player_cards = outcome["player_cards"]
    hand.dealer_cards = outcome["dealer_cards"]
    hand.result = DecPokerHand.RESULT_WIN if outcome["won"] else DecPokerHand.RESULT_LOSE
    hand.reward_amount = _hand_prize(hand, outcome) if outcome["won"] else Decimal("0")
    hand.reward_asset_name = hand.game_instance.reward_asset_name if outcome["won"] else ""
    hand.reserved_reward = hand.reward_amount
    hand.outcome_detail = {
        **hand.outcome_detail,
        "player_score": list(outcome["player_score"]),
        "dealer_score": list(outcome["dealer_score"]),
        "bonus": outcome["bonus"],
    }
    hand.server_seed_revealed = hand.server_seed_secret
    hand.server_seed_secret = ""
    hand.last_step_at = timezone.now()


def _finish(hand):
    """Reveal a hand whose bets are paid, then pay its prize."""
    ledger = DecPokerPayoutLedgerEntry
    with transaction.atomic():
        # Two visitors can both pick up an interrupted hand. Only the first may reveal it:
        # saving a stale copy would make a prize that was already sent look unpaid.
        claimed = DecPokerHand.objects.filter(
            pk=hand.pk, settlement_status=DecPokerHand.SETTLEMENT_STATUS_SETTLING,
        ).exclude(server_seed_secret="").update(last_step_at=timezone.now())
        hand = _reload(hand)
        if not claimed:
            return hand
        policy = hand.payout_policy
        _reveal(hand)
        if hand.reward_amount > 0:
            hand.reward_status = DecPokerHand.PAYMENT_DUE
        else:
            hand.settlement_status = DecPokerHand.SETTLEMENT_STATUS_SETTLED
            hand.settled_at = timezone.now()
        hand.save()
        if hand.double_status == DecPokerHand.PAYMENT_SENT:
            _append_dec_poker_ledger_entry(
                hand, policy, ledger.EVENT_DOUBLE_SPEND_SETTLED,
                currency="EVR", stake_amount=hand.opening_wager_evr,
                balance_delta=-hand.opening_wager_evr, external_txid=hand.double_txid,
                event_data=_wager_split(hand.game_instance, hand.opening_wager_evr)[1],
            )
        elif hand.double_status == DecPokerHand.PAYMENT_FAILED:
            _append_dec_poker_ledger_entry(
                hand, policy, ledger.EVENT_DOUBLE_NOT_PAID,
                currency="EVR", event_data={"played_as": hand.choice},
            )
        _append_dec_poker_ledger_entry(
            hand, policy, ledger.EVENT_HAND_RESOLVED,
            currency=policy.payout_currency, stake_amount=hand.wager_evr, payout_amount=hand.reward_amount,
            event_data={
                "result": hand.result,
                "choice": hand.choice,
                "swapped_index": hand.swapped_index,
                "bonus": hand.outcome_detail["bonus"],
            },
        )
    if hand.reward_amount > 0:
        return _pay_prize(hand)
    _publish_events(hand)
    return hand


def _pay_prize(hand):
    claimed = DecPokerHand.objects.filter(
        pk=hand.pk,
        settlement_status=DecPokerHand.SETTLEMENT_STATUS_SETTLING,
        reward_status=DecPokerHand.PAYMENT_DUE,
    ).update(reward_status=DecPokerHand.PAYMENT_SENDING, last_step_at=timezone.now())
    hand = _reload(hand)
    if not claimed:
        return hand

    try:
        txid = _send_prize(hand)
    except BroadcastUncertain as exc:
        hand.reward_status = DecPokerHand.PAYMENT_UNCERTAIN
        hand.reward_txid = exc.txid
        _hold_for_a_person(hand, f"The outcome of the prize payment is unknown: {exc}")
        return hand
    except Exception as exc:
        # The network does not have this payment, so it is safe to try again later.
        logger.warning("Prize for DEC hand %s was not sent and will be retried: %s", hand.pk, exc)
        hand.reward_status = DecPokerHand.PAYMENT_DUE
        hand.settlement_error = PRIZE_NEEDS_EVR if isinstance(exc, InsufficientFeeBalance) else str(exc)
        hand.save(update_fields=["reward_status", "settlement_error"])
        return hand

    hand.reward_txid = txid
    hand.reward_status = DecPokerHand.PAYMENT_SENT
    hand.settlement_status = DecPokerHand.SETTLEMENT_STATUS_SETTLED
    hand.settlement_error = ""
    hand.settled_at = timezone.now()
    hand.save(update_fields=[
        "reward_txid", "reward_status", "settlement_status", "settlement_error", "settled_at",
    ])
    try:
        _append_dec_poker_ledger_entry(
            hand, hand.payout_policy, DecPokerPayoutLedgerEntry.EVENT_REWARD_PAYOUT_SETTLED,
            currency=hand.payout_policy.payout_currency, payout_amount=hand.reward_amount,
            balance_delta=hand.reward_amount, external_txid=txid,
        )
    except Exception as exc:
        _hold_for_a_person(hand, f"The prize was paid but could not be recorded: {exc}")
        return hand
    _publish_events(hand)
    return hand


def _hold_for_a_person(hand, reason):
    """Stop a hand whose payment outcome is unknown, and show what it would owe."""
    if hand.server_seed_secret:
        _reveal(hand, hand.choice or dec_rules.CHOICE_STAND, hand.swapped_index)
    hand.settlement_status = DecPokerHand.SETTLEMENT_STATUS_RECONCILIATION_REQUIRED
    hand.settlement_error = reason
    hand.save()
    logger.error("DEC hand %s needs a person to check it: %s", hand.pk, reason)
    try:
        _append_dec_poker_ledger_entry(
            hand, hand.payout_policy, DecPokerPayoutLedgerEntry.EVENT_RECONCILIATION_REQUIRED,
            currency=hand.payout_policy.payout_currency, stake_amount=hand.wager_evr,
            payout_amount=hand.reward_amount,
            external_txid=hand.reward_txid or hand.double_txid or hand.spend_txid,
            event_data={"reason": reason},
        )
    except Exception:
        logger.exception("The ledger entry for held DEC hand %s could not be written.", hand.pk)


def _publish_events(hand):
    """Announce a settled hand on the shared channel. The payments are already final."""
    ledger = {entry.event_type: entry for entry in hand.payout_ledger_entries.all()}
    spend = ledger[DecPokerPayoutLedgerEntry.EVENT_WAGER_SPEND_SETTLED]
    shared = {
        "rule_version": dec_rules.RULE_VERSION_2,
        "server_seed_hash": hand.server_seed_hash,
        "fairness_nonce": hand.fairness_nonce,
        "payout_policy_version": hand.payout_policy_version,
        "payout_policy_hash": hand.payout_policy_hash,
        "settlement_id": str(hand.settlement_id),
    }
    spend_event = broadcast_dec_stage(hand.game_instance, "game_spend_recorded", hand.player, {
        **shared,
        "wager_evr": str(hand.wager_evr),
        "opening_wager_evr": str(hand.opening_wager_evr),
        "treasury_amount_evr": spend.event_data["treasury_amount_evr"],
        "vault_amount_evr": spend.event_data["vault_amount_evr"],
        "spend_txid": hand.spend_txid,
        "double_txid": hand.double_txid,
        "choice": hand.choice,
        "client_seed": hand.client_seed,
        "ledger_entry_hash": spend.entry_hash,
    })
    reward_event = {"status": DecPokerHand.MESSAGE_STATUS_SKIPPED, "txid": ""}
    if hand.reward_amount > 0:
        reward_event = broadcast_dec_stage(hand.game_instance, "game_reward_distributed", hand.player, {
            **shared,
            "reward_asset_name": hand.reward_asset_name,
            "reward_amount": str(hand.reward_amount),
            "bonus": hand.outcome_detail["bonus"],
            "reward_txid": hand.reward_txid,
            "ledger_entry_hash": ledger[DecPokerPayoutLedgerEntry.EVENT_REWARD_PAYOUT_SETTLED].entry_hash,
        })
    hand.outcome_detail = {
        **hand.outcome_detail, "message_events": {"spend": spend_event, "reward": reward_event},
    }
    hand.spend_message_txid = str(spend_event.get("txid") or "")
    hand.reward_message_txid = str(reward_event.get("txid") or "")
    hand.spend_message_status = spend_event.get("status") or DecPokerHand.MESSAGE_STATUS_SKIPPED
    hand.reward_message_status = reward_event.get("status") or DecPokerHand.MESSAGE_STATUS_SKIPPED
    hand.save(update_fields=[
        "outcome_detail", "spend_message_txid", "reward_message_txid",
        "spend_message_status", "reward_message_status",
    ])


# ---------- Hands nobody is looking at ----------


def hold_lost_prizes(network=None):
    """Hand prizes to a person that were sent and are not on the network any more. Returns how many."""
    now, held = timezone.now(), 0
    hands = DecPokerHand.objects.filter(
        settlement_status=DecPokerHand.SETTLEMENT_STATUS_SETTLED, reward_status=DecPokerHand.PAYMENT_SENT,
        settled_at__range=(now - DEC_PRIZE_WATCH_TIME, now - timedelta(hours=1)),
    ).exclude(reward_txid="")
    if network:
        hands = hands.filter(game_instance__network_mode=network)
    for hand in hands.order_by("pk"):
        hand = _reload(hand)
        with using_network_mode(hand.game_instance.network_mode):
            lost = lookup_transaction(hand.reward_txid) == TRANSACTION_ABSENT
        if lost:
            hand.reward_status = DecPokerHand.PAYMENT_UNCERTAIN
            _hold_for_a_person(hand, "The prize was sent, but the network does not have it any more.")
            held += 1
    return held


def finish_waiting_hands(instance=None, network=None):
    """Stand for players who ran out of time and send prizes that are still due.

    Runs whenever someone uses a table and from the finish_dealer_hands command. One
    hand that cannot be finished never stops the others. Returns counts for reporting.
    """
    now = timezone.now()
    hands = DecPokerHand.objects.exclude(opening_wager_evr=0).filter(settlement_status__in=(
        DecPokerHand.SETTLEMENT_STATUS_ACCEPTED,
        DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE,
        DecPokerHand.SETTLEMENT_STATUS_SETTLING,
    ))
    if instance is not None:
        hands = hands.filter(game_instance=instance)
    if network:
        hands = hands.filter(game_instance__network_mode=network)
    counts = {"stood": 0, "paid": 0, "held": 0, "waiting": 0, "errors": 0}
    for hand in hands.order_by("pk"):
        try:
            counts[_move_on(_reload(hand), now)] += 1
        except Exception:
            logger.exception("DEC hand %s could not be moved on.", hand.pk)
            counts["errors"] += 1
    return counts


def _move_on(hand, now):
    interrupted = hand.last_step_at is not None and hand.last_step_at < now - DEC_INTERRUPTED_AFTER
    if _is_waiting(hand):
        if hand.choose_by is None or hand.choose_by > now:
            return "waiting"
        _choose(hand, dec_rules.CHOICE_STAND, None, automatically=True)
        return "stood"

    paying = (
        hand.settlement_status == DecPokerHand.SETTLEMENT_STATUS_ACCEPTED
        or hand.reward_status == DecPokerHand.PAYMENT_SENDING
        or (hand.double_status == DecPokerHand.PAYMENT_SENDING and not hand.is_revealed)
    )
    if paying:
        # The step stopped in the middle of a payment, so nobody knows whether it was sent.
        if not interrupted:
            return "waiting"
        if hand.reward_status == DecPokerHand.PAYMENT_SENDING:
            hand.reward_status = DecPokerHand.PAYMENT_UNCERTAIN
        elif hand.double_status == DecPokerHand.PAYMENT_SENDING:
            hand.double_status = DecPokerHand.PAYMENT_UNCERTAIN
            hand.wager_evr = hand.opening_wager_evr * 2
        _hold_for_a_person(hand, "The app stopped while a payment was being sent. Check the network for it.")
        return "held"

    if hand.last_step_at is not None and hand.last_step_at > now - DEC_PRIZE_RETRY_AFTER:
        return "waiting"
    finished = _pay_prize(hand) if hand.is_revealed else _finish(hand)
    return "paid" if finished.settlement_status == DecPokerHand.SETTLEMENT_STATUS_SETTLED else "waiting"
