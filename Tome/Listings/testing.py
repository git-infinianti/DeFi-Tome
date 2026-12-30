"""Deals a hand of the retired dealer game, so that finishing and paying one can still be tested."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import dec_rules
from .dec_hands import _pay_wager, _wager_split
from .dec_service import (
    DEC_CHOICE_SECONDS,
    _append_dec_poker_ledger_entry,
    _ensure_instance_fairness_material,
    _payout_policy_snapshot,
    _sha256_hex,
    ensure_dec_poker_payout_policy,
)
from .models import DecPokerHand, DecPokerPayoutLedgerEntry


def deal_hand(player, instance, wager, client_seed='lucky', key=''):
    """A hand as the game left it once its bet was paid. The site itself can't deal any more."""
    policy = ensure_dec_poker_payout_policy(instance)
    _ensure_instance_fairness_material(instance)
    seed, nonce = str(instance.active_server_seed_secret), int(instance.next_hand_nonce or 1)
    cards = dec_rules.opening_cards(seed, client_seed, nonce)
    _outputs, parts = _wager_split(instance, wager)
    ledger = DecPokerPayoutLedgerEntry
    now = timezone.now()
    with transaction.atomic():
        instance.active_server_seed_secret, instance.active_server_seed_hash = '', ''
        instance.next_hand_nonce = nonce + 1
        instance.save()
        hand = DecPokerHand.objects.create(
            game_instance=instance, player=player, payout_policy=policy, payout_policy_version=policy.version,
            payout_policy_hash=policy.policy_hash, payout_policy_snapshot=_payout_policy_snapshot(policy),
            idempotency_key=key or f'hand-{instance.pk}-{nonce}',
            settlement_status=DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE,
            wager_evr=wager, opening_wager_evr=wager,
            reserved_reward=dec_rules.largest_prize(
                instance.reward_per_win, instance.entry_fee_evr, wager, instance.reward_asset_units,
            ),
            dealt_cards=cards, player_cards=cards,
            outcome_detail={'rule_version': dec_rules.RULE_VERSION_2, 'house_rule': policy.house_rule},
            client_seed=client_seed, server_seed_hash=_sha256_hex(seed), server_seed_secret=seed,
            fairness_nonce=nonce, fairness_digest=_sha256_hex(f'{seed}:{client_seed}:{nonce}'),
            last_step_at=now, choose_by=now + timedelta(seconds=DEC_CHOICE_SECONDS),
        )
        _append_dec_poker_ledger_entry(
            hand, policy, ledger.EVENT_WAGER_ACCEPTED, currency='EVR', stake_amount=wager, event_data=parts,
        )
    hand.spend_txid = _pay_wager(instance, player, wager)
    hand.save(update_fields=['spend_txid'])
    _append_dec_poker_ledger_entry(
        hand, policy, ledger.EVENT_WAGER_SPEND_SETTLED, currency='EVR', stake_amount=wager, balance_delta=-wager,
        external_txid=hand.spend_txid, event_data=parts,
    )
    return hand
