from __future__ import annotations

import json
import secrets
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation, localcontext

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.utils import timezone

from API.models import MessageChannelPolicy
from API.channel_event_protocol import add_payload_checksum, validate_channel_event_payload
from API.channel_console_lib import DEFAULT_ALLOWED_STAGES
from API.channel_console_service import (
    create_channel_console_asset_for_user,
    validate_channel_console_asset,
)
from API.unified_workflow_policy import (
    UNIFIED_WORKFLOW_CHANNEL_KEY,
    UNIFIED_WORKFLOW_CHANNEL_TAG,
    UNIFIED_WORKFLOW_DESCRIPTION,
    UNIFIED_WORKFLOW_POLICY_VERSION,
    UNIFIED_WORKFLOW_STRICT_RULES,
)
from Media.kubo_api import KuboAPIUploader
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, get_current_network_mode, using_network_mode
from Wallet.models import UserWallet, WalletAddress, WalletProfile
from Wallet.addresses import public_address, store_wallet_address
from Wallet.node_keys import import_key_to_node
from Wallet.rpc import (
    RPC,
    create_raw_asset_transfer_transaction,
    get_restricted_asset_authority_evidence,
    sign_and_broadcast_raw_transaction,
)
from Wallet.wallet import Wallet

from . import dec_rules
from .dec_rules import (
    best_two_card_score as _best_two_card_score,
    sha256_hex as _sha256_hex,
    shuffled_deck as _deterministic_shuffled_deck,
    two_card_score as _two_card_score,
)
from .models import (
    DecPokerAuditAuthority,
    DecPokerGameInstance,
    DecPokerHand,
    DecPokerPayoutLedgerEntry,
    DecPokerPayoutPolicy,
    DecPokerMarketValuation,
)


DEC_CHANNEL_KEY = UNIFIED_WORKFLOW_CHANNEL_KEY
DEC_POLICY_PUBLICATION_STAGE = "payout_policy_published"
DEC_CHANNEL_ALLOWED_STAGES = tuple(DEFAULT_ALLOWED_STAGES)
DEC_HOUSE_RULE_LEGACY = "dealer_wins_ties"
DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE = "dealer_best_two_of_three_wins_ties"
DEC_PAYOUT_POLICY_SCHEMA_VERSION = 2
DEC_PAYOUT_RULE_VERSION = dec_rules.RULE_VERSION_2
# How long a player may think before the hand stands by itself.
DEC_CHOICE_SECONDS = 300
# A payment step that has not finished after this long was interrupted.
DEC_INTERRUPTED_AFTER = timedelta(minutes=10)
DEC_PRIZE_RETRY_AFTER = timedelta(minutes=1)
# Sent prizes may still be counted in the vault's confirmed balance for this long.
DEC_PRIZE_CONFIRMATION_TIME = timedelta(minutes=10)
DEC_PAYOUT_RTP_DISCLOSURE = (
    "Wagers settle in EVR and wins settle in a separate DEC reward asset. "
    "A percentage RTP is not stated without a versioned, independently auditable "
    "EVR-to-reward-asset valuation snapshot."
)
DEC_GAME_EVENT_TYPE = "dec_game_event"
DEC_GAME_INSTANCE_AGGREGATE_TYPE = "dec_poker_game_instance"
DEC_HAND_AGGREGATE_TYPE = "dec_poker_hand"
DEC_PAYOUT_POLICY_AGGREGATE_TYPE = "dec_poker_payout_policy"
DEC_HAND_STAGE_SEQUENCES = {
    "game_spend_recorded": 1,
    "game_reward_distributed": 2,
}


def _to_decimal(value, *, default=Decimal("0")):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return default


def _decimal_string(value):
    with localcontext() as context:
        context.prec = 50
        normalized_value = _to_decimal(value).quantize(Decimal("0.00000001"))
    return format(normalized_value, "f")


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _fraction_string(value):
    return _decimal_string(Decimal(value.numerator) / Decimal(value.denominator))


def _table_odds(instance):
    """Exact odds of the current rules for this table's prize and token precision."""
    return dec_rules.best_play_report(
        _decimal_string(instance.reward_per_win),
        int(instance.reward_asset_units),
    )


def _expected_reward_per_wager(instance):
    """Average prize for every smallest bet staked by a player who chooses best."""
    average = _table_odds(instance)["average_prize_per_bet"]
    with localcontext() as context:
        context.prec = 50
        return (Decimal(average.numerator) / Decimal(average.denominator)).quantize(Decimal("0.00000001"))


def dec_poker_maximum_wager(instance):
    return _to_decimal(instance.entry_fee_evr) * dec_rules.MAXIMUM_BET_MULTIPLE


def _build_dec_poker_payout_table(instance, version, market_valuation=None):
    reward_per_win = _to_decimal(instance.reward_per_win)
    minimum_wager = _to_decimal(instance.entry_fee_evr)
    units = int(instance.reward_asset_units)
    if reward_per_win <= 0:
        raise ValueError("DEC payout policy requires a positive reward per win.")
    if minimum_wager <= 0:
        raise ValueError("DEC payout policy requires a positive minimum wager.")

    def prize(**options):
        return dec_rules.prize_amount(reward_per_win, minimum_wager, minimum_wager, units, **options)

    if prize() <= 0:
        raise ValueError("The reward per win is smaller than the smallest unit of the reward asset.")

    maximum_wager = dec_poker_maximum_wager(instance)
    odds = _table_odds(instance)
    win = odds["win_probability"]
    payout_table = {
        "schema_version": DEC_PAYOUT_POLICY_SCHEMA_VERSION,
        "policy_version": int(version),
        "game_rule_version": DEC_PAYOUT_RULE_VERSION,
        "house_rule": DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE,
        "wager": {
            "currency": "EVR",
            "minimum_amount": _decimal_string(minimum_wager),
            "maximum_amount": _decimal_string(maximum_wager),
        },
        "payout": {
            "currency": str(instance.reward_asset_name),
            "units": units,
            "win_amount": _decimal_string(reward_per_win),
            "scales_with_wager": True,
            "rounding": "down",
            "cap_amount": _decimal_string(
                dec_rules.largest_prize(reward_per_win, minimum_wager, maximum_wager, units)
            ),
        },
        "choices": {
            "seconds": DEC_CHOICE_SECONDS,
            "when_time_runs_out": dec_rules.CHOICE_STAND,
            "double": {"extra_wager_multiple": "1", "prize_multiple": "2"},
            "swap": {"cards": 1, "replacement_position_in_shuffle": 6},
        },
        "bonuses": [
            {
                "bonus": bonus,
                "prize_multiple": format(Decimal(multiple.numerator) / Decimal(multiple.denominator), "f"),
                "payout_amount": _decimal_string(prize(bonus=bonus)),
            }
            for bonus, multiple in dec_rules.BONUSES
        ],
        "bonuses_stack": False,
        "outcomes": [
            {
                "result": DecPokerHand.RESULT_WIN,
                "probability_numerator": win.numerator,
                "probability_denominator": win.denominator,
                "payout_amount": _decimal_string(prize()),
            },
            {
                "result": DecPokerHand.RESULT_LOSE,
                "probability_numerator": win.denominator - win.numerator,
                "probability_denominator": win.denominator,
                "payout_amount": "0",
            },
        ],
        "strategy": dec_rules.published_strategy(odds),
        "expected_return": {
            "currency": str(instance.reward_asset_name),
            "amount_per_wager": _decimal_string(_expected_reward_per_wager(instance)),
            "amount_per_hand": _fraction_string(odds["average_prize_per_hand"]),
            "average_wagers_per_hand": _fraction_string(odds["average_bets_per_hand"]),
        },
        "rtp": {
            "status": DecPokerPayoutPolicy.RTP_STATUS_VALUATION_REQUIRED,
            "percent": None,
            "disclosure": DEC_PAYOUT_RTP_DISCLOSURE,
        },
    }
    if market_valuation is None:
        return payout_table

    payout_table["expected_return"]["evr_amount_per_wager"] = _decimal_string(
        market_valuation.expected_return_evr
    )
    payout_table["rtp"] = {
        "status": DecPokerPayoutPolicy.RTP_STATUS_DISCLOSED,
        "percent": format(_to_decimal(market_valuation.rtp_percent).quantize(Decimal("0.000001")), "f"),
        "disclosure": (
            "Percentage RTP is derived from the versioned direct "
            f"{instance.reward_asset_name}/EVR settled-execution valuation snapshot "
            f"{market_valuation.valuation_hash}."
        ),
        "valuation": {
            "valuation_hash": str(market_valuation.valuation_hash),
            "source_type": str(market_valuation.source_type),
            "trading_pair_id": int(market_valuation.trading_pair_id),
            "base_token": str(market_valuation.trading_pair.base_token),
            "quote_token": str(market_valuation.trading_pair.quote_token),
            "price_evr_per_reward_asset": _decimal_string(
                market_valuation.price_evr_per_reward_asset
            ),
            "source_execution_count": int(market_valuation.source_execution_count),
            "source_volume": _decimal_string(market_valuation.source_volume),
            "source_started_at": market_valuation.source_started_at.isoformat(),
            "source_ended_at": market_valuation.source_ended_at.isoformat(),
        },
    }
    return payout_table


def _payout_policy_snapshot(policy):
    return {
        "policy_version": int(policy.version),
        "policy_hash": str(policy.policy_hash),
        "payout_table": policy.payout_table,
    }


def _payout_policy_matches_instance(policy, instance):
    """True when the policy states this table's current terms under the current rules."""
    if not _payout_policy_matches_terms(policy, instance):
        return False
    table = policy.payout_table or {}
    return (
        table.get("game_rule_version") == DEC_PAYOUT_RULE_VERSION
        and (table.get("payout") or {}).get("units") == int(instance.reward_asset_units)
    )


def _payout_policy_matches_terms(policy, instance):
    if policy is None:
        return False
    table = policy.payout_table or {}
    payout = table.get("payout") or {}
    wager = table.get("wager") or {}
    return (
        str(payout.get("currency") or "") == str(instance.reward_asset_name)
        and _to_decimal(payout.get("win_amount")) == _to_decimal(instance.reward_per_win)
        and _to_decimal(wager.get("minimum_amount")) == _to_decimal(instance.entry_fee_evr)
    )


def publish_dec_poker_payout_policy(instance, *, market_valuation=None, actor_user=None):
    if instance is None or not getattr(instance, "pk", None):
        raise ValueError("A saved DEC game instance is required to publish a payout policy.")
    if market_valuation is not None:
        if market_valuation.game_instance_id != instance.pk:
            raise ValueError("A DEC payout policy can only use its own game's market valuation.")
        if actor_user is None:
            raise ValueError("A configured audit authority must publish a DEX-valued DEC payout policy.")

    authority_evidence = {}
    if market_valuation is not None:
        _authority, authority_evidence = _require_dec_poker_audit_authority(
            instance,
            actor_user=actor_user,
            purpose="publish a DEX-valued payout policy",
            require_game_manager=True,
        )

    with transaction.atomic():
        locked_instance = DecPokerGameInstance.objects.select_for_update().get(pk=instance.pk)
        latest_policy = locked_instance.payout_policies.order_by("-version").first()
        next_version = int(latest_policy.version) + 1 if latest_policy else 1
        payout_table = _build_dec_poker_payout_table(
            locked_instance,
            next_version,
            market_valuation=market_valuation,
        )
        policy_hash = _sha256_hex(_canonical_json(payout_table))
        payout = payout_table["payout"]
        wager = payout_table["wager"]
        rtp = payout_table["rtp"]
        publication_event = {}
        if market_valuation is not None:
            publication_policy = _active_dec_policy(
                locked_instance.network_mode,
                required_stages=(DEC_POLICY_PUBLICATION_STAGE,),
            )
            if publication_policy is None:
                raise ValueError(
                    "A verified DEC messaging channel that declares payout_policy_published "
                    "is required before publishing a DEX-valued policy."
                )
            publication_event = broadcast_dec_stage(
                locked_instance,
                DEC_POLICY_PUBLICATION_STAGE,
                actor_user,
                {
                    "payout_policy_version": next_version,
                    "payout_policy_hash": policy_hash,
                    "valuation_hash": market_valuation.valuation_hash,
                    "trading_pair_id": market_valuation.trading_pair_id,
                    "price_evr_per_reward_asset": _decimal_string(
                        market_valuation.price_evr_per_reward_asset
                    ),
                    "rtp_percent": format(_to_decimal(market_valuation.rtp_percent), "f"),
                },
            )
            if publication_event.get("status") != "broadcasted":
                raise ValueError(
                    "DEC payout-policy publication was not recorded on the required messaging channel: "
                    f"{publication_event.get('reason') or 'unknown channel error'}"
                )
        policy = DecPokerPayoutPolicy.objects.create(
            game_instance=locked_instance,
            market_valuation=market_valuation,
            version=next_version,
            game_rule_version=str(payout_table["game_rule_version"]),
            house_rule=str(payout_table["house_rule"]),
            wager_currency=str(wager["currency"]),
            payout_currency=str(payout["currency"]),
            minimum_wager_evr=_to_decimal(wager["minimum_amount"]),
            reward_per_win=_to_decimal(payout["win_amount"]),
            payout_cap_amount=_to_decimal(payout["cap_amount"]),
            win_probability_numerator=int(
                payout_table["outcomes"][0]["probability_numerator"]
            ),
            win_probability_denominator=int(
                payout_table["outcomes"][0]["probability_denominator"]
            ),
            expected_reward_per_wager=_to_decimal(
                payout_table["expected_return"]["amount_per_wager"]
            ),
            rtp_status=str(rtp["status"]),
            rtp_percent=_to_decimal(rtp["percent"]) if rtp["percent"] is not None else None,
            rtp_disclosure=str(rtp["disclosure"]),
            payout_table=payout_table,
            authority_evidence={
                "authority": authority_evidence,
                "publication_event": publication_event,
            } if market_valuation is not None else {},
            policy_hash=policy_hash,
        )
        locked_instance.active_payout_policy = policy
        locked_instance.save(update_fields=["active_payout_policy", "updated_at"])
    return policy


def ensure_dec_poker_payout_policy(instance):
    active_policy = getattr(instance, "active_payout_policy", None)
    if _payout_policy_matches_instance(active_policy, instance):
        return active_policy
    # Someone else may have published while this copy of the table was in memory.
    current = DecPokerGameInstance.objects.select_related("active_payout_policy").get(pk=instance.pk)
    if not _payout_policy_matches_instance(current.active_payout_policy, instance):
        old_policy = current.active_payout_policy
        if old_policy is not None and not _payout_policy_matches_terms(old_policy, instance):
            raise ValueError(
                "The active DEC payout policy does not match this game's current terms. "
                "Publish a new payout-policy version before accepting wagers."
            )
        # The table still runs on older rules, so it moves to the current ones here.
        try:
            instance.active_payout_policy = publish_dec_poker_payout_policy(instance)
            return instance.active_payout_policy
        except IntegrityError:
            current.refresh_from_db()
            if not _payout_policy_matches_instance(current.active_payout_policy, instance):
                raise
    instance.active_payout_policy = current.active_payout_policy
    return instance.active_payout_policy


def verify_dec_poker_audit_authority(authority):
    if authority is None or not getattr(authority, "pk", None):
        raise ValueError("A saved DEC audit authority is required.")
    if not WalletAddress.objects.filter(
        wallet__user=authority.authority_account,
        network_mode=authority.network_mode,
        address=authority.authority_address,
    ).exists():
        message = "The configured audit authority address is not owned by the configured authority account."
        DecPokerAuditAuthority.objects.filter(pk=authority.pk).update(
            last_verified_at=timezone.now(),
            last_verification_evidence={},
            last_verification_error=message,
        )
        raise ValueError(message)

    try:
        evidence = get_restricted_asset_authority_evidence(
            authority.restricted_asset_name,
            authority.required_verifier_string,
            authority.required_qualifier_name,
            authority.authority_address,
            authority.minimum_restricted_asset_balance,
            network_mode=authority.network_mode,
        )
    except Exception as exc:
        message = f"Unable to verify DEC restricted audit authority on the network: {exc}"
        DecPokerAuditAuthority.objects.filter(pk=authority.pk).update(
            last_verified_at=timezone.now(),
            last_verification_evidence={},
            last_verification_error=message,
        )
        raise ValueError(message) from exc

    DecPokerAuditAuthority.objects.filter(pk=authority.pk).update(
        last_verified_at=timezone.now(),
        last_verification_evidence=evidence,
        last_verification_error="" if evidence.get("is_authorized") else "Restricted authority requirements were not met.",
    )
    if not evidence.get("is_authorized"):
        raise ValueError("The configured DEC restricted audit authority is not currently authorized on the network.")
    return evidence


def _require_dec_poker_audit_authority(
    instance,
    *,
    actor_user,
    purpose,
    require_game_manager=False,
):
    authority = DecPokerAuditAuthority.objects.filter(
        network_mode=instance.network_mode,
        status=DecPokerAuditAuthority.STATUS_ACTIVE,
    ).select_related("authority_account").first()
    if authority is None:
        raise ValueError(
            f"An active restricted DEC audit authority is required to {purpose}."
        )
    if require_game_manager and authority.authority_account_id != instance.manager_account_id:
        raise ValueError(
            f"The DEC audit authority must be this game's manager to {purpose}."
        )
    is_authority_account = authority.authority_account_id == getattr(actor_user, "pk", None)
    is_delegated_superuser = bool(getattr(actor_user, "is_superuser", False)) and not is_authority_account
    if not is_authority_account and not is_delegated_superuser:
        raise ValueError(
            f"Only the configured DEC audit authority account or a superuser may {purpose}."
        )

    evidence = verify_dec_poker_audit_authority(authority)
    return authority, {
        **evidence,
        "operation": {
            "operator_account_id": getattr(actor_user, "pk", None),
            "operator_username": str(getattr(actor_user, "username", "") or ""),
            "authority_account_id": authority.authority_account_id,
            "manager_account_id": instance.manager_account_id,
            "delegated_superuser": is_delegated_superuser,
        },
    }


def _enforced_dec_poker_settlement_authority_evidence(instance):
    authority = DecPokerAuditAuthority.objects.filter(
        network_mode=instance.network_mode,
        status=DecPokerAuditAuthority.STATUS_ACTIVE,
        enforce_settlement_writes=True,
    ).select_related("authority_account").first()
    if authority is None:
        return None
    if authority.authority_account_id != instance.manager_account_id:
        raise ValueError(
            "DEC settlement writes are enabled for a restricted authority that does not manage this game."
        )
    _authority, evidence = _require_dec_poker_audit_authority(
        instance,
        actor_user=instance.manager_account,
        purpose="write a payout-ledger event",
    )
    return evidence


def _ledger_hash_payload(
    *,
    game_instance_id,
    hand_id,
    payout_policy_id,
    sequence,
    event_type,
    correlation_id,
    idempotency_key,
    player_identifier,
    currency,
    stake_amount,
    payout_amount,
    balance_delta,
    result,
    payout_policy_version,
    payout_policy_hash,
    odds_snapshot,
    rng_evidence,
    external_txid,
    event_data,
    occurred_at,
    previous_entry_hash,
):
    return {
        "game_instance_id": int(game_instance_id),
        "hand_id": int(hand_id),
        "payout_policy_id": int(payout_policy_id),
        "sequence": int(sequence),
        "event_type": str(event_type),
        "correlation_id": str(correlation_id),
        "idempotency_key": str(idempotency_key),
        "player_identifier": str(player_identifier),
        "currency": str(currency),
        "stake_amount": _decimal_string(stake_amount),
        "payout_amount": _decimal_string(payout_amount),
        "balance_delta": _decimal_string(balance_delta),
        "result": str(result),
        "payout_policy_version": int(payout_policy_version),
        "payout_policy_hash": str(payout_policy_hash),
        "odds_snapshot": odds_snapshot or {},
        "rng_evidence": rng_evidence or {},
        "external_txid": str(external_txid),
        "event_data": event_data or {},
        "occurred_at": occurred_at.isoformat(),
        "previous_entry_hash": str(previous_entry_hash),
    }


def _hand_rng_evidence(hand):
    return {
        "server_seed_hash": str(hand.server_seed_hash),
        "client_seed": str(hand.client_seed),
        "fairness_nonce": int(hand.fairness_nonce),
        "fairness_digest": str(hand.fairness_digest),
    }


def _append_dec_poker_ledger_entry(
    hand,
    policy,
    event_type,
    *,
    currency,
    stake_amount=Decimal("0"),
    payout_amount=Decimal("0"),
    balance_delta=Decimal("0"),
    external_txid="",
    event_data=None,
):
    existing_entry = DecPokerPayoutLedgerEntry.objects.filter(
        hand=hand,
        event_type=event_type,
    ).first()
    if existing_entry is not None:
        return existing_entry

    authority_evidence = _enforced_dec_poker_settlement_authority_evidence(
        hand.game_instance
    )
    entry_event_data = dict(event_data or {})
    if authority_evidence is not None:
        entry_event_data["audit_authority"] = authority_evidence

    with transaction.atomic():
        locked_instance = DecPokerGameInstance.objects.select_for_update().get(
            pk=hand.game_instance_id
        )
        existing_entry = DecPokerPayoutLedgerEntry.objects.filter(
            hand=hand,
            event_type=event_type,
        ).first()
        if existing_entry is not None:
            return existing_entry

        previous_entry = DecPokerPayoutLedgerEntry.objects.filter(
            game_instance=locked_instance,
        ).order_by("-sequence").first()
        previous_hash = str(previous_entry.entry_hash) if previous_entry else ""
        sequence = int(previous_entry.sequence) + 1 if previous_entry else 1
        occurred_at = timezone.now()
        odds_snapshot = policy.payout_table or {}
        rng_evidence = _hand_rng_evidence(hand)
        payload = _ledger_hash_payload(
            game_instance_id=locked_instance.pk,
            hand_id=hand.pk,
            payout_policy_id=policy.pk,
            sequence=sequence,
            event_type=event_type,
            correlation_id=hand.settlement_id,
            idempotency_key=hand.idempotency_key,
            player_identifier=f"user:{hand.player_id}",
            currency=currency,
            stake_amount=stake_amount,
            payout_amount=payout_amount,
            balance_delta=balance_delta,
            result=hand.result,
            payout_policy_version=policy.version,
            payout_policy_hash=policy.policy_hash,
            odds_snapshot=odds_snapshot,
            rng_evidence=rng_evidence,
            external_txid=external_txid,
            event_data=entry_event_data,
            occurred_at=occurred_at,
            previous_entry_hash=previous_hash,
        )
        entry_hash = _sha256_hex(_canonical_json(payload))
        return DecPokerPayoutLedgerEntry.objects.create(
            game_instance=locked_instance,
            hand=hand,
            payout_policy=policy,
            sequence=sequence,
            event_type=event_type,
            correlation_id=hand.settlement_id,
            idempotency_key=hand.idempotency_key,
            player_identifier=f"user:{hand.player_id}",
            currency=str(currency),
            stake_amount=_to_decimal(stake_amount),
            payout_amount=_to_decimal(payout_amount),
            balance_delta=_to_decimal(balance_delta),
            result=str(hand.result),
            payout_policy_version=policy.version,
            payout_policy_hash=policy.policy_hash,
            odds_snapshot=odds_snapshot,
            rng_evidence=rng_evidence,
            external_txid=str(external_txid or ""),
            event_data=entry_event_data,
            occurred_at=occurred_at,
            previous_entry_hash=previous_hash,
            entry_hash=entry_hash,
        )


def verify_dec_poker_payout_ledger(hand):
    if hand is None:
        raise ValueError("A hand record is required.")

    entries = list(
        DecPokerPayoutLedgerEntry.objects.filter(
            game_instance_id=hand.game_instance_id
        ).order_by("sequence")
    )
    hand_entries = [entry for entry in entries if entry.hand_id == hand.pk]
    expected_sequence = 1
    expected_previous_hash = ""
    sequence_matches = True
    hash_chain_matches = True
    for entry in entries:
        payload = _ledger_hash_payload(
            game_instance_id=entry.game_instance_id,
            hand_id=entry.hand_id,
            payout_policy_id=entry.payout_policy_id,
            sequence=entry.sequence,
            event_type=entry.event_type,
            correlation_id=entry.correlation_id,
            idempotency_key=entry.idempotency_key,
            player_identifier=entry.player_identifier,
            currency=entry.currency,
            stake_amount=entry.stake_amount,
            payout_amount=entry.payout_amount,
            balance_delta=entry.balance_delta,
            result=entry.result,
            payout_policy_version=entry.payout_policy_version,
            payout_policy_hash=entry.payout_policy_hash,
            odds_snapshot=entry.odds_snapshot,
            rng_evidence=entry.rng_evidence,
            external_txid=entry.external_txid,
            event_data=entry.event_data,
            occurred_at=entry.occurred_at,
            previous_entry_hash=entry.previous_entry_hash,
        )
        sequence_matches = sequence_matches and entry.sequence == expected_sequence
        hash_chain_matches = hash_chain_matches and (
            entry.previous_entry_hash == expected_previous_hash
            and entry.entry_hash == _sha256_hex(_canonical_json(payload))
        )
        expected_sequence += 1
        expected_previous_hash = entry.entry_hash

    snapshot = hand.payout_policy_snapshot or {}
    payout_table = snapshot.get("payout_table") or {}
    policy_hash_matches = bool(
        hand.payout_policy_id
        and hand.payout_policy_hash
        and hand.payout_policy_hash == snapshot.get("policy_hash")
        and hand.payout_policy_hash == _sha256_hex(_canonical_json(payout_table))
    )
    return {
        "entry_count": len(hand_entries),
        "chain_entry_count": len(entries),
        "sequence_matches": sequence_matches,
        "hash_chain_matches": hash_chain_matches,
        "policy_hash_matches": policy_hash_matches,
        "is_valid": bool(hand_entries) and sequence_matches and hash_chain_matches and policy_hash_matches,
    }


def _normalize_network_mode(network_mode):
    """The network of a game, or the active one for something new."""
    mode = str(network_mode or get_current_network_mode()).strip().lower()
    if mode not in (NETWORK_TESTNET, NETWORK_MAINNET):
        raise ValueError(f"Unknown Evrmore network: {mode}.")
    return mode


def _broadcast_raw_transaction(transaction_data, wif_keys):
    raw_tx = str((transaction_data or {}).get("raw_tx") or "").strip()
    if not raw_tx:
        raise ValueError("The raw transaction builder did not return a transaction payload.")

    txid = str(sign_and_broadcast_raw_transaction(raw_tx, wif_keys=wif_keys) or "").strip()
    if not txid:
        raise ValueError("The raw transaction workflow did not return a broadcast transaction id.")
    return {
        "txid": txid,
        **transaction_data,
    }


def _ensure_system_user():
    system_user, _created = User.objects.get_or_create(
        username="system",
        defaults={
            "email": "system@defitome.local",
            "is_active": True,
            "is_staff": True,
        },
    )
    if not system_user.has_usable_password():
        system_user.set_unusable_password()
        system_user.save(update_fields=["password"])
    return system_user


def _ensure_wallet(user):
    wallet = getattr(user, "user_wallet", None)
    if wallet:
        return wallet
    return UserWallet.objects.create(
        user=user,
        name=f"{user.username} Wallet",
        entropy=secrets.token_hex(16),
        passphrase="",
    )


def _wallet_for(user_wallet, network_mode):
    return Wallet(
        user_wallet.entropy,
        user_wallet.passphrase,
        network_mode=network_mode,
    )


def _ensure_external_address(user_wallet, network_mode, index):
    record = WalletAddress.objects.filter(
        wallet=user_wallet,
        network_mode=network_mode,
        account=0,
        index=index,
        is_change=False,
    ).first()
    if record:
        return record

    record = store_wallet_address(user_wallet, network_mode, index)
    import_key_to_node(record.wif, record.address)
    return record


def _next_external_index(user_wallet, network_mode):
    highest = WalletAddress.objects.filter(
        wallet=user_wallet,
        network_mode=network_mode,
        account=0,
        is_change=False,
    ).order_by("-index").values_list("index", flat=True).first()
    if highest is None:
        return 0
    return int(highest) + 1


def _primary_address_and_wif(user, network_mode):
    user_wallet = getattr(user, "user_wallet", None)
    if user_wallet is None:
        raise ValueError("A wallet is required.")

    address_record = WalletAddress.objects.filter(
        wallet=user_wallet,
        network_mode=network_mode,
        is_change=False,
    ).order_by("account", "index").first()
    if address_record is None:
        address_record = _ensure_external_address(user_wallet, network_mode, 0)

    wif = str(address_record.wif or "").strip()
    if not wif:
        wif = _wallet_for(user_wallet, network_mode).get_wif_for_address(address_record.address)

    return address_record.address, wif


def _upload_json(payload, file_name):
    payload_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return KuboAPIUploader().upload_bytes(
        payload_bytes,
        file_name=file_name,
        pin=True,
        cid_version=0,
    )


def _new_server_seed():
    return secrets.token_hex(32)


def _ensure_instance_fairness_material(instance):
    if instance.active_server_seed_secret and instance.active_server_seed_hash:
        return

    seed = _new_server_seed()
    instance.active_server_seed_secret = seed
    instance.active_server_seed_hash = _sha256_hex(seed)
    instance.active_house_rule = DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE
    if not instance.next_hand_nonce:
        instance.next_hand_nonce = 1
    instance.save(update_fields=[
        "active_server_seed_secret",
        "active_server_seed_hash",
        "active_house_rule",
        "next_hand_nonce",
        "updated_at",
    ])


def ensure_shared_dec_channel(user, payload):
    network_mode = _normalize_network_mode(payload.get("network_mode"))
    existing = _active_dec_policy(network_mode)
    if existing:
        _refresh_dec_channel_policy(existing)
        return {
            "created": False,
            "policy": existing,
            "txid": str(existing.issuance_txid or ""),
            "channel_name": str(existing.channel_name or ""),
            "chain_metadata_status": str(existing.chain_metadata_status or ""),
        }

    existing = MessageChannelPolicy.objects.filter(
        channel_key=DEC_CHANNEL_KEY,
        network_mode=network_mode,
        version=UNIFIED_WORKFLOW_POLICY_VERSION,
        status="active",
    ).order_by("-version").first()
    if existing:
        _refresh_dec_channel_policy(existing)
        return {
            "created": False,
            "policy": existing,
            "txid": str(existing.issuance_txid or ""),
            "channel_name": str(existing.channel_name or ""),
            "chain_metadata_status": str(existing.chain_metadata_status or ""),
        }

    admin_asset = str(payload.get("channel_admin_asset") or "").strip().upper()
    channel_tag = str(payload.get("channel_tag") or UNIFIED_WORKFLOW_CHANNEL_TAG).strip()
    if not admin_asset:
        raise ValueError("A shared DEC channel admin asset is required before creating the first game.")
    if not channel_tag:
        raise ValueError("A shared DEC channel tag is required before creating the first game.")

    with using_network_mode(network_mode):
        creation = create_channel_console_asset_for_user(user, {
            "admin_asset": admin_asset,
            "channel_tag": channel_tag,
            "channel_key": DEC_CHANNEL_KEY,
            "channel_name": str(payload.get("channel_name") or "DeFiTome Unified v5 Console").strip(),
            "network_mode": network_mode,
            "channel_version": UNIFIED_WORKFLOW_POLICY_VERSION,
            "metadata": {
                "description": UNIFIED_WORKFLOW_DESCRIPTION,
                "allowed_stages": list(DEC_CHANNEL_ALLOWED_STAGES),
                "strict_rules": {
                    **UNIFIED_WORKFLOW_STRICT_RULES,
                    "auto_broadcast": False,
                },
                "console_type": "defitome_workflow_event",
            },
        })

    policy = MessageChannelPolicy.objects.filter(
        channel_key=DEC_CHANNEL_KEY,
        network_mode=network_mode,
        version=UNIFIED_WORKFLOW_POLICY_VERSION,
    ).first()
    if policy is None:
        raise ValueError("Unable to create the shared DEC v5 channel policy.")
    _refresh_dec_channel_policy(policy)
    return {
        "created": not bool(creation.get("existing_issuance")),
        "policy": policy,
        "txid": str(creation.get("txid") or ""),
        "channel_name": str(creation.get("channel_asset_name") or ""),
        "chain_metadata_status": str(getattr(policy, "chain_metadata_status", "") or ""),
    }


def _hand_prize(hand, outcome, *, doubled=None):
    """The prize for a won hand, from the terms recorded with that hand."""
    table = (hand.payout_policy_snapshot or {})["payout_table"]
    return dec_rules.prize_amount(
        table["payout"]["win_amount"],
        table["wager"]["minimum_amount"],
        hand.opening_wager_evr,
        table["payout"]["units"],
        bonus=outcome["bonus"],
        doubled=hand.choice == dec_rules.CHOICE_DOUBLE if doubled is None else doubled,
    )


class HandStillOpen(ValueError):
    """The hand cannot be checked yet, because that would show hidden cards."""


def _verify_two_step_hand(hand):
    recomputed = dec_rules.play_out(
        hand.server_seed_revealed,
        hand.client_seed,
        hand.fairness_nonce,
        hand.choice,
        hand.swapped_index,
    )
    result = DecPokerHand.RESULT_WIN if recomputed["won"] else DecPokerHand.RESULT_LOSE
    expected_prize = _hand_prize(hand, recomputed) if recomputed["won"] else Decimal("0")
    matches = {
        "player_cards_match": (
            recomputed["player_cards"] == hand.player_cards
            and recomputed["dealt_cards"] == hand.dealt_cards
        ),
        "dealer_cards_match": recomputed["dealer_cards"] == hand.dealer_cards,
        "result_match": result == hand.result,
        "digest_match": recomputed["fairness_digest"] == hand.fairness_digest,
        "commitment_match": _sha256_hex(hand.server_seed_revealed) == hand.server_seed_hash,
        # A hand whose payments did not finish owes no prize until someone has checked it.
        "prize_match": (
            hand.settlement_status != DecPokerHand.SETTLEMENT_STATUS_SETTLED
            or expected_prize == hand.reward_amount
        ),
    }
    return {
        **matches,
        "rule_version": dec_rules.RULE_VERSION_2,
        "house_rule": DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE,
        "house_rule_label": dec_poker_house_rule_label(DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE),
        "is_valid": all(matches.values()),
        "recomputed": {**recomputed, "result": result},
    }


def verify_dec_poker_hand(hand):
    if hand is None:
        raise ValueError("A hand record is required.")
    if not hand.server_seed_revealed:
        raise HandStillOpen("This hand is still being played. It can be checked once it is over.")
    outcome_detail = hand.outcome_detail or {}
    if outcome_detail.get("rule_version") == dec_rules.RULE_VERSION_2:
        return _verify_two_step_hand(hand)
    recomputed = _draw_simple_poker_hand(
        hand.server_seed_revealed,
        hand.client_seed,
        hand.fairness_nonce,
        house_rule=outcome_detail.get("house_rule", DEC_HOUSE_RULE_LEGACY),
    )
    player_cards_match = recomputed["player_cards"] == (hand.player_cards or [])
    dealer_cards_match = recomputed["dealer_cards"] == (hand.dealer_cards or [])
    result_match = recomputed["result"] == str(hand.result or "")
    digest_match = recomputed["fairness_digest"] == str(hand.fairness_digest or "")
    commitment_match = _sha256_hex(hand.server_seed_revealed) == str(hand.server_seed_hash or "")
    return {
        "player_cards_match": player_cards_match,
        "dealer_cards_match": dealer_cards_match,
        "result_match": result_match,
        "digest_match": digest_match,
        "commitment_match": commitment_match,
        "house_rule": recomputed["house_rule"],
        "house_rule_label": dec_poker_house_rule_label(recomputed["house_rule"]),
        "is_valid": all([
            player_cards_match,
            dealer_cards_match,
            result_match,
            digest_match,
            commitment_match,
        ]),
        "recomputed": recomputed,
    }


def _active_dec_policy(network_mode, required_stages=()):
    required = {str(stage).strip().lower() for stage in DEC_CHANNEL_ALLOWED_STAGES}
    required.update(str(stage).strip().lower() for stage in required_stages if str(stage).strip())
    policies = MessageChannelPolicy.objects.filter(
        channel_key=DEC_CHANNEL_KEY,
        network_mode=network_mode,
        version__gte=UNIFIED_WORKFLOW_POLICY_VERSION,
        status="active",
        chain_metadata_status=MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED,
    ).order_by("-version")

    for policy in policies:
        allowed = {str(stage).strip().lower() for stage in (policy.allowed_stages or [])}
        if required.issubset(allowed):
            return policy
    return None


def _refresh_dec_channel_policy(policy):
    if policy is None:
        return None

    try:
        with using_network_mode(policy.network_mode):
            validation = validate_channel_console_asset(
                policy.channel_name,
                network_mode=policy.network_mode,
            )
    except Exception as exc:
        policy.chain_metadata_error = str(exc)
        policy.save(update_fields=["chain_metadata_error", "updated_at"])
        return policy

    policy.chain_metadata_status = MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED
    policy.chain_metadata_error = ""
    policy.metadata_ipfs_cid = str(validation.get("ipfs_cid") or policy.metadata_ipfs_cid)
    policy.save(update_fields=[
        "chain_metadata_status",
        "chain_metadata_error",
        "metadata_ipfs_cid",
        "updated_at",
    ])
    return policy


def _channel_signer(policy):
    candidates = []
    for account in (policy.manager_account, policy.owner_account):
        if account and account.pk not in {item.pk for item in candidates}:
            candidates.append(account)

    for account in candidates:
        user_wallet = getattr(account, "user_wallet", None)
        if user_wallet is None:
            continue

        profile = WalletProfile.objects.select_related("address").filter(
            wallet=user_wallet,
            network_mode=policy.network_mode,
            is_main=True,
        ).first()
        address_record = profile.address if profile else WalletAddress.objects.filter(
            wallet=user_wallet,
            network_mode=policy.network_mode,
            account=0,
            index=0,
            is_change=False,
        ).first()
        if address_record is None:
            continue

        balances = RPC.listassetbalancesbyaddress(address_record.address) or {}
        if _to_decimal(balances.get(policy.channel_name, 0)) >= Decimal("1"):
            wif = str(address_record.wif or "").strip()
            if not wif:
                wif = _wallet_for(user_wallet, policy.network_mode).get_wif_for_address(address_record.address)
            return address_record.address, wif

    raise ValueError(f"No policy owner or manager address holds message channel {policy.channel_name}.")


def _stable_dec_aggregate_id(instance, aggregate_type, source_key):
    return str(uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"defitome:{_normalize_network_mode(instance.network_mode)}:{aggregate_type}:{source_key}",
    ))


def _build_dec_stage_payload(instance, stage, actor_user, details):
    normalized_stage = str(stage or "").strip().lower()
    if normalized_stage not in set(DEC_CHANNEL_ALLOWED_STAGES):
        raise ValueError(f"Unsupported DEC channel stage: {normalized_stage!r}.")
    instance_id = getattr(instance, "pk", None) or getattr(instance, "id", None)
    if not instance_id:
        raise ValueError("DEC channel events require a saved game instance.")

    event_context = dict(details or {})
    network_mode = _normalize_network_mode(instance.network_mode)
    transaction_id = ""
    if normalized_stage in DEC_HAND_STAGE_SEQUENCES:
        settlement_id = str(event_context.get("settlement_id") or "").strip()
        try:
            aggregate_id = str(uuid.UUID(settlement_id))
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError(
                f"DEC {normalized_stage} channel events require a hand settlement_id UUID."
            ) from exc
        aggregate_type = DEC_HAND_AGGREGATE_TYPE
        aggregate_sequence = DEC_HAND_STAGE_SEQUENCES[normalized_stage]
        transaction_id = str(
            event_context.get(
                "spend_txid" if normalized_stage == "game_spend_recorded" else "reward_txid",
            ) or ""
        ).strip()
    elif normalized_stage == "game_instance_created":
        aggregate_type = DEC_GAME_INSTANCE_AGGREGATE_TYPE
        aggregate_id = _stable_dec_aggregate_id(instance, aggregate_type, instance_id)
        aggregate_sequence = 1
        transaction_id = str(event_context.get("issue_txid") or "").strip()
    elif normalized_stage == DEC_POLICY_PUBLICATION_STAGE:
        try:
            policy_version = int(event_context.get("payout_policy_version"))
        except (TypeError, ValueError) as exc:
            raise ValueError("DEC payout-policy channel events require a positive policy version.") from exc
        if policy_version < 1:
            raise ValueError("DEC payout-policy channel events require a positive policy version.")
        aggregate_type = DEC_PAYOUT_POLICY_AGGREGATE_TYPE
        aggregate_id = _stable_dec_aggregate_id(instance, aggregate_type, policy_version)
        aggregate_sequence = 1
    else:
        raise ValueError(f"DEC channel stage {normalized_stage!r} is not replayable.")

    event_id = str(uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"defitome:{network_mode}:{aggregate_type}:{aggregate_id}:{aggregate_sequence}",
    ))
    payload = {
        "event_type": DEC_GAME_EVENT_TYPE,
        "event_version": 1,
        "event_id": event_id,
        "created_at": timezone.now().isoformat(),
        "network_mode": network_mode,
        "aggregate_type": aggregate_type,
        "aggregate_id": aggregate_id,
        "aggregate_sequence": aggregate_sequence,
        "stage": normalized_stage,
        "correlation_id": aggregate_id,
        "details": {
            "actor": public_address(actor_user, network_mode),
            "game_instance": {
                "id": int(instance_id),
                "reward_asset_name": str(instance.reward_asset_name or ""),
            },
            "context": event_context,
        },
    }
    if transaction_id:
        payload["transaction_id"] = transaction_id
    return add_payload_checksum(payload)


def broadcast_dec_stage(instance, stage, actor_user, details):
    """Publish one event of a game. actor_user, whose action it records, pays the network fee."""
    network_mode = _normalize_network_mode(instance.network_mode)
    policy = None
    payload_cid = ""
    try:
        policy = _active_dec_policy(network_mode, required_stages=(stage,))
        if not policy:
            return {
                "status": "skipped",
                "reason": "no_active_verified_dec_policy",
                "txid": "",
                "policy_id": None,
            }

        payload = _build_dec_stage_payload(instance, stage, actor_user, details)
        validate_channel_event_payload(
            payload,
            getattr(policy, "allowed_stages", DEC_CHANNEL_ALLOWED_STAGES),
        )
        upload = _upload_json(payload, f"dec-{instance.id}-{stage}.json")
        payload_cid = str(upload.cid or "")
        with using_network_mode(network_mode):
            signer_address, signer_wif = _channel_signer(policy)
            fee_address, fee_wif = signer_address, signer_wif
            if actor_user is not None:
                fee_address, fee_wif = _primary_address_and_wif(actor_user, network_mode)
            result = _broadcast_raw_transaction(
                create_raw_asset_transfer_transaction(
                    from_address=signer_address,
                    to_address=signer_address,
                    asset_name=policy.channel_name,
                    asset_quantity=Decimal("1"),
                    message=upload.cid,
                    expire_time=0,
                    chain_unconfirmed=True,
                    fee_address=fee_address,
                ),
                list(dict.fromkeys([signer_wif, fee_wif])),
            )
    except Exception as exc:
        return {
            "status": "failed",
            "reason": str(exc),
            "txid": "",
            "payload_cid": payload_cid,
            "policy_id": getattr(policy, "id", None),
        }

    txid = str(result.get("txid") or "").strip()
    return {
        "status": "broadcasted" if txid else "failed",
        "txid": txid,
        "payload_cid": payload_cid,
        "policy_id": policy.id,
    }


def _normalize_dec_house_rule(house_rule):
    normalized_rule = str(house_rule or "").strip().lower()
    if normalized_rule == DEC_HOUSE_RULE_LEGACY:
        return DEC_HOUSE_RULE_LEGACY
    return DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE


def dec_poker_house_rule_label(house_rule):
    normalized_rule = _normalize_dec_house_rule(house_rule)
    if normalized_rule == DEC_HOUSE_RULE_LEGACY:
        return "Dealer plays two cards and wins ties."
    return "Dealer selects the best two of three cards and wins ties."


def _draw_simple_poker_hand(
    server_seed,
    client_seed,
    nonce,
    house_rule=DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE,
):
    normalized_house_rule = _normalize_dec_house_rule(house_rule)
    deck = _deterministic_shuffled_deck(server_seed, client_seed, nonce)
    player_cards = deck[:2]
    player_score = _two_card_score(player_cards)
    if normalized_house_rule == DEC_HOUSE_RULE_LEGACY:
        dealer_cards = deck[2:4]
        dealer_score = _two_card_score(dealer_cards)
    else:
        dealer_cards = deck[2:5]
        dealer_score = _best_two_card_score(dealer_cards)
    if player_score > dealer_score:
        result = DecPokerHand.RESULT_WIN
    else:
        result = DecPokerHand.RESULT_LOSE

    return {
        "player_cards": player_cards,
        "dealer_cards": dealer_cards,
        "player_score": player_score,
        "dealer_score": dealer_score,
        "result": result,
        "house_rule": normalized_house_rule,
        "fairness_digest": _sha256_hex(f"{server_seed}:{client_seed}:{nonce}"),
    }

