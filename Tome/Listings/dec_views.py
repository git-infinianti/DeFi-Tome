"""The arcade lobby, and what is left of the retired dealer game.

The dealer game deals no new hands. What stays: open hands can be finished, past hands can be
read and checked, and an admin can send back what is left in a table's vault.
"""
import logging
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from API.channel_console_service import get_owned_admin_assets
from API.models import MessageChannelPolicy
from API.unified_workflow_policy import UNIFIED_WORKFLOW_POLICY_VERSION
from Casino.age import adults_only
from Poker.services import lobby_context
from Practice.chain import PracticeError
from Practice.page import announce, attempt
from Quibloom.models import Garden
from Tome.rpc_client import get_current_network_mode, using_network_mode
from User.password_check import password_required

from .dec_closing import leftovers, returns_of, send_back
from .dec_display import (
    bonus_rows,
    choice_felt,
    closed_felt,
    describe_dec_poker_hand,
    finished_hands,
    parse_choice,
    result_felt,
    table_result_hands,
)
from .dec_hands import choose_dec_poker_hand, finish_waiting_hands, open_hand_for
from .dec_service import (
    DEC_CHANNEL_ALLOWED_STAGES,
    DEC_CHANNEL_KEY,
    HandStillOpen,
    dec_poker_house_rule_label,
    dec_poker_maximum_wager,
    ensure_dec_poker_payout_policy,
    ensure_shared_dec_channel,
    verify_dec_poker_audit_authority,
    verify_dec_poker_hand,
    verify_dec_poker_payout_ledger,
)
from .models import DecPokerAuditAuthority, DecPokerGameInstance, DecPokerHand


logger = logging.getLogger(__name__)

PAST_HANDS_SHOWN = 50


def _can_manage_dec_admin(user):
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


def _can_configure_dec_audit_authority(user):
    return bool(user and user.is_authenticated and user.is_superuser)


def _shared_dec_channel_health(network_mode):
    policies = MessageChannelPolicy.objects.filter(
        channel_key=DEC_CHANNEL_KEY,
        network_mode=network_mode,
        version__gte=UNIFIED_WORKFLOW_POLICY_VERSION,
    ).order_by('-version')
    active_policy = policies.filter(status='active').first()
    return {
        "active_policy": active_policy,
        "all_policies": list(policies[:5]),
        "is_healthy": bool(
            active_policy
            and active_policy.chain_metadata_status == MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED
            and set(DEC_CHANNEL_ALLOWED_STAGES).issubset(set(active_policy.allowed_stages or []))
        ),
    }


def _audit_authority_context(network_mode):
    authority = DecPokerAuditAuthority.objects.filter(
        network_mode=network_mode,
    ).select_related("authority_account").first()
    return {
        "audit_authority": authority,
        "audit_authority_accounts": get_user_model().objects.order_by("username"),
    }


def _payout_policy_display(policy):
    payout_table = policy.payout_table or {}
    payout = payout_table.get("payout") or {}
    expected_return = payout_table.get("expected_return") or {}
    outcomes = []
    for outcome in payout_table.get("outcomes") or []:
        numerator = Decimal(str(outcome.get("probability_numerator") or 0))
        denominator = Decimal(str(outcome.get("probability_denominator") or 0))
        probability_percent = None
        if denominator > 0:
            probability_percent = f"{(numerator / denominator * Decimal('100')):.6f}"
        outcomes.append({
            **outcome,
            "probability_percent": probability_percent,
        })
    return {
        "policy": policy,
        "outcomes": outcomes,
        "payout": payout,
        "expected_return": expected_return,
        "rtp": payout_table.get("rtp") or {},
    }


def _remember_stage(request, table_key, hand, stage):
    """Let the next page view play the reveal, once."""
    request.session[f"dec_poker_stage_{table_key}"] = [hand.pk, stage]


def _take_stage(request, table_key, hand):
    hand_id, stage = request.session.pop(f"dec_poker_stage_{table_key}", None) or (None, "")
    return stage if hand is not None and hand.pk == hand_id else ""


def _amount(value):
    return f"{Decimal(value).normalize():f}"


@login_required
def dec_poker_lobby(request):
    past_hands = finished_hands().filter(game_instance__network_mode=get_current_network_mode())
    return render(request, "listings/dec_poker_lobby.html", {
        "has_past_hands": past_hands.exists(),
        "game_coins": list(Garden.objects.here().filter(status=Garden.STATUS_OPEN).values_list("coin", flat=True)),
        "queen_of_hearts": {"rank": "Q", "suit": "H"},
        "jack_of_clubs": {"rank": "J", "suit": "C"},
        "ten_of_diamonds": {"rank": "10", "suit": "D"},
        "show_admin_link": _can_manage_dec_admin(request.user),
        **lobby_context(request.user),
    })


@login_required
def dec_poker_hands(request):
    """Past hands of the dealer game, for reading and checking."""
    network = get_current_network_mode()
    hands = finished_hands().filter(
        game_instance__network_mode=network,
    ).select_related("game_instance", "player").order_by("-created_at")
    is_mine = request.GET.get("whose") == "mine"
    if is_mine:
        hands = hands.filter(player=request.user)
    return render(request, "listings/dec_poker_hands.html", {
        "hands": [describe_dec_poker_hand(hand) for hand in hands[:PAST_HANDS_SHOWN]],
        "is_mine": is_mine,
        "shown": PAST_HANDS_SHOWN,
        "tables": DecPokerGameInstance.objects.filter(network_mode=network).order_by("title"),
    })


def _closing_rows(instances):
    """Every table with what is left in its vault. The network may not answer, so one table never hides another."""
    returned = returns_of(instances)
    rows = []
    for instance in instances:
        row = {"table": instance, "returned": returned[instance.pk]}
        try:
            row["left"] = leftovers(instance)
        except PracticeError as exc:
            row["problem"] = str(exc)
        rows.append(row)
    return rows


def _send_back(request, network_mode):
    instance = get_object_or_404(
        DecPokerGameInstance.objects.select_related("vault_profile__address", "vault_profile__wallet", "creator"),
        pk=request.POST.get("instance_id"), network_mode=network_mode,
    )
    # A hand that ran out of time first gets its prize.
    finish_waiting_hands(instance)
    action = attempt(request, send_back, request.user, instance)
    if action is not None:
        announce(request, action, f"What was left at {instance.title} goes back to {instance.creator.username}.")


@login_required
@password_required('manage poker games', recent_ok=True)
def dec_poker_admin(request):
    if not _can_manage_dec_admin(request.user):
        messages.error(request, "Admin privileges are required to manage DEC games.")
        return redirect("dec_poker_lobby")

    network_mode = get_current_network_mode()

    if request.method == "POST":
        action = str(request.POST.get("action") or "").strip().lower()

        if action == "configure_audit_authority":
            if not _can_configure_dec_audit_authority(request.user):
                messages.error(request, "Superuser privileges are required to configure DEC audit authority.")
                return redirect("dec_poker_admin")
            try:
                account = get_user_model().objects.get(
                    username=str(request.POST.get("authority_account") or "").strip(),
                )
                minimum_balance = Decimal(
                    str(request.POST.get("minimum_restricted_asset_balance") or "1").strip()
                )
                if minimum_balance <= 0:
                    raise ValueError("Minimum restricted asset balance must be greater than zero.")
                DecPokerAuditAuthority.objects.update_or_create(
                    network_mode=network_mode,
                    defaults={
                        "authority_account": account,
                        "authority_address": str(request.POST.get("authority_address") or "").strip(),
                        "restricted_asset_name": str(
                            request.POST.get("restricted_asset_name") or ""
                        ).strip().upper(),
                        "required_qualifier_name": str(
                            request.POST.get("required_qualifier_name") or ""
                        ).strip().upper(),
                        "required_verifier_string": str(
                            request.POST.get("required_verifier_string") or ""
                        ).strip(),
                        "minimum_restricted_asset_balance": minimum_balance,
                        "enforce_settlement_writes": request.POST.get("enforce_settlement_writes") == "on",
                        "status": DecPokerAuditAuthority.STATUS_DRAFT,
                        "last_verified_at": None,
                        "last_verification_evidence": {},
                        "last_verification_error": "",
                    },
                )
                messages.info(request, "DEC audit authority saved as draft. Verify it on the network before activation.")
            except Exception as exc:
                messages.error(request, f"Unable to configure DEC audit authority: {exc}")
            return redirect("dec_poker_admin")

        if action == "verify_audit_authority":
            if not _can_configure_dec_audit_authority(request.user):
                messages.error(request, "Superuser privileges are required to activate DEC audit authority.")
                return redirect("dec_poker_admin")
            authority = DecPokerAuditAuthority.objects.filter(network_mode=network_mode).first()
            if authority is None:
                messages.error(request, "Configure a DEC audit authority before verification.")
                return redirect("dec_poker_admin")
            try:
                verify_dec_poker_audit_authority(authority)
                authority.status = DecPokerAuditAuthority.STATUS_ACTIVE
                authority.save(update_fields=["status", "updated_at"])
                messages.success(request, "DEC audit authority verified and activated.")
            except Exception as exc:
                messages.error(request, f"DEC audit authority remains inactive: {exc}")
            return redirect("dec_poker_admin")

        if action == "suspend_audit_authority":
            if not _can_configure_dec_audit_authority(request.user):
                messages.error(request, "Superuser privileges are required to suspend DEC audit authority.")
                return redirect("dec_poker_admin")
            authority = DecPokerAuditAuthority.objects.filter(network_mode=network_mode).first()
            if authority is not None:
                authority.status = DecPokerAuditAuthority.STATUS_SUSPENDED
                authority.save(update_fields=["status", "updated_at"])
                messages.info(request, "DEC audit authority was suspended.")
            return redirect("dec_poker_admin")

        if action == "send_back":
            _send_back(request, network_mode)
            return redirect("dec_poker_admin")

        if action == "create_shared_channel":
            try:
                channel_result = ensure_shared_dec_channel(request.user, {
                    "network_mode": network_mode,
                    "channel_admin_asset": request.POST.get("channel_admin_asset"),
                    "channel_tag": request.POST.get("channel_tag"),
                    "channel_name": request.POST.get("channel_name"),
                })
                if channel_result["created"]:
                    if channel_result["chain_metadata_status"] == MessageChannelPolicy.CHAIN_METADATA_STATUS_PENDING:
                        messages.info(
                            request,
                            (
                                f"Submitted shared DEC channel {channel_result['channel_name']}; "
                                "the unified v5 channel is awaiting metadata verification."
                            ),
                        )
                    else:
                        messages.success(
                            request,
                            (
                                f"Created shared DEC channel {channel_result['channel_name']} "
                                f"with metadata status {channel_result['chain_metadata_status']}."
                            ),
                        )
                else:
                    messages.info(
                        request,
                        (
                            f"Shared DEC channel {channel_result['channel_name']} already has a recorded issuance; "
                            f"metadata status is {channel_result['chain_metadata_status']}."
                        ),
                    )
            except Exception as exc:
                messages.error(request, f"Unable to create shared DEC channel: {exc}")
            return redirect("dec_poker_admin")

    instances = list(DecPokerGameInstance.objects.filter(
        network_mode=network_mode,
    ).select_related("vault_profile__address", "creator").order_by("-created_at"))
    with using_network_mode(network_mode):
        owned_admin_assets = get_owned_admin_assets(request.user, network_mode=network_mode)
    return render(request, "listings/dec_poker_admin.html", {
        "network_mode": network_mode,
        "tables": _closing_rows(instances),
        "channel_health": _shared_dec_channel_health(network_mode),
        "owned_admin_assets": owned_admin_assets,
        "can_configure_audit_authority": _can_configure_dec_audit_authority(request.user),
        **_audit_authority_context(network_mode),
    })


def _spends_evr(request):
    """Only a double pays. Standing and swapping never wait for a password, and nothing is dealt any more."""
    return request.POST.get("action") != "play_hand" and not (
        request.POST.get("action") == "choose"
        and str(request.POST.get("choice") or "").startswith(("stand", "swap"))
    )


def _choose_from_form(request, instance):
    hand = get_object_or_404(
        DecPokerHand, pk=request.POST.get("hand_id"), game_instance=instance, player=request.user,
    )
    choice, swap_index = parse_choice(request.POST.get("choice"))
    hand = choose_dec_poker_hand(hand, choice, swap_index)
    if not hand.is_revealed:
        messages.info(request, "This hand is being finished. Check again in a moment.")
        return
    # The table itself shows who won, after the cards are turned over.
    _remember_stage(request, instance.pk, hand, "reveal")
    if hand.chosen_automatically and choice != hand.choice:
        messages.warning(request, "Your time to choose had run out, so the hand stood.")
    if hand.double_status == DecPokerHand.PAYMENT_FAILED:
        messages.warning(
            request,
            "Your second bet could not be paid, so the hand was played as Stand. "
            f"{hand.outcome_detail.get('double_error', '')}",
        )
    if DecPokerHand.MESSAGE_STATUS_FAILED in (hand.spend_message_status, hand.reward_message_status):
        messages.warning(request, "Hand settled, but a channel event is pending reconciliation.")


@login_required
def dec_poker_instance(request, instance_id):
    # Only a double costs anything, and only what costs something waits for the age question.
    is_double = request.method == "POST" and request.POST.get("choice") == "double"
    return (adults_only(_table_page) if is_double else _table_page)(request, instance_id)


@password_required('play this hand', recent_ok=True, when=_spends_evr)
def _table_page(request, instance_id):
    instance = get_object_or_404(
        DecPokerGameInstance.objects.select_related("vault_profile__address", "active_payout_policy"),
        pk=instance_id,
    )
    is_here = instance.network_mode == get_current_network_mode()
    # On the other network, only for those who have to finish a hand there, or see how it ended.
    if not is_here and not DecPokerHand.objects.filter(game_instance=instance, player=request.user).exists():
        raise Http404

    if request.method == "POST":
        action = str(request.POST.get("action") or "").strip().lower()
        try:
            if action == "play_hand":
                messages.error(request, "The dealer game has ended, so no new hands are played. Nothing was paid.")
            elif action == "choose":
                _choose_from_form(request, instance)
        except ValueError as exc:
            messages.error(request, str(exc))
        except Http404:
            raise
        except Exception:
            logger.exception("A dealer hand request failed for user_id=%s.", request.user.pk)
            messages.error(request, "Something went wrong. Nothing more will be paid until you try again.")
        return redirect("dec_poker_instance", instance_id=instance.id)

    finish_waiting_hands(instance)
    instance.refresh_from_db()
    payout_display = _payout_policy_display(ensure_dec_poker_payout_policy(instance))
    table_hands = finished_hands().filter(
        game_instance=instance,
    ).select_related("player").order_by("-created_at")

    open_hand = open_hand_for(request.user, instance)
    if open_hand is not None:
        stage = _take_stage(request, instance.pk, open_hand)
        felt = choice_felt(
            open_hand.dealt_cards, second_bet=f"{_amount(open_hand.opening_wager_evr)} EVR", stage=stage,
        )
    else:
        last_hand = table_result_hands().filter(
            game_instance=instance, player=request.user,
        ).order_by("-created_at").first()
        if last_hand is not None:
            shown = describe_dec_poker_hand(last_hand)
            felt = result_felt(
                shown, f"{_amount(last_hand.reward_amount)} {instance.reward_asset_name}",
                stage=_take_stage(request, instance.pk, last_hand),
            )
        else:
            felt = closed_felt()

    choose_seconds = 0
    if open_hand is not None and open_hand.choose_by is not None:
        choose_seconds = max(0, int((open_hand.choose_by - timezone.now()).total_seconds()))
    context = {
        "instance": instance,
        "felt": felt,
        "open_hand": open_hand,
        "choose_seconds": choose_seconds,
        "hands": [describe_dec_poker_hand(hand) for hand in table_hands[:25]],
        "maximum_wager": dec_poker_maximum_wager(instance),
        "bonuses": bonus_rows(),
        "house_rule_label": dec_poker_house_rule_label(payout_display["policy"].house_rule),
        "treasury_split_percent": f"{(instance.wager_treasury_bps / 100):.2f}",
        "vault_split_percent": f"{((10000 - instance.wager_treasury_bps) / 100):.2f}",
        "payout_policy": payout_display["policy"],
        "payout_outcomes": payout_display["outcomes"],
        "payout_expected_return": payout_display["expected_return"],
        "payout_rtp": payout_display["rtp"],
    }
    return render(request, "listings/dec_poker_instance.html", context)


@login_required
def dec_poker_hand_verify(request, hand_id):
    hand = get_object_or_404(
        DecPokerHand.objects.select_related("game_instance", "player", "payout_policy"),
        pk=hand_id,
    )
    try:
        verification = verify_dec_poker_hand(hand)
    except HandStillOpen as exc:
        if request.GET.get("format") == "json":
            return JsonResponse({"success": False, "error": str(exc)}, status=409)
        messages.info(request, str(exc))
        return redirect("dec_poker_instance", instance_id=hand.game_instance_id)
    ledger_verification = verify_dec_poker_payout_ledger(hand)
    ledger_entries = hand.payout_ledger_entries.select_related("payout_policy").order_by("sequence")
    if request.GET.get("format") == "json":
        return JsonResponse({
            "success": True,
            "hand_id": hand.id,
            "verification": verification,
            "ledger_verification": ledger_verification,
        })
    return render(request, "listings/dec_poker_verify.html", {
        "hand": hand,
        "shown_hand": describe_dec_poker_hand(hand),
        "verification": verification,
        "ledger_verification": ledger_verification,
        "ledger_entries": ledger_entries,
    })
