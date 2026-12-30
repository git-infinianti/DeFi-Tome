"""The two-step dealer game: rules, exact odds, payments, hidden cards and practice."""

import random
import uuid
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from io import StringIO
from itertools import combinations
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.admin.sites import site as admin_site
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from Casino.limits import SpendingLimitReached, check_spend, limits_for, set_daily_cap
from Listings import dec_hands, dec_payments, dec_rules, practice
from Listings.channel_reconciliation import _hand_mismatches
from Listings.dec_display import (
    BEST_PLAY_TIP,
    best_play_tip,
    card_name,
    describe_dec_poker_hand,
    parse_choice,
    result_felt,
)
from Listings.dec_service import (
    DEC_CHOICE_SECONDS,
    DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE,
    HandStillOpen,
    _draw_simple_poker_hand,
    _payout_policy_snapshot,
    _sha256_hex,
    ensure_dec_poker_payout_policy,
    verify_dec_poker_hand,
    verify_dec_poker_payout_ledger,
)
from Listings.models import (
    DecPokerGameInstance,
    DecPokerHand,
    DecPokerPayoutLedgerEntry,
    DecPokerPayoutPolicy,
    PracticeBankroll,
    PracticeHand,
)
from Tome.rpc_client import using_network_mode
from User.testing import confirm_password_recently
from Wallet.models import UserWallet, WalletAddress, WalletProfile
from Wallet.rpc import BroadcastUncertain, InsufficientFeeBalance, InsufficientSpendableBalance


def card(text):
    return {"rank": text[:-1], "suit": text[-1]}


def cards(text):
    return [card(item) for item in text.split()]


class DealerRuleTests(SimpleTestCase):
    def test_bonuses(self):
        for hand, bonus in (
            ("JS JH", dec_rules.BONUS_HIGH_PAIR),
            ("AS AH", dec_rules.BONUS_HIGH_PAIR),
            ("10S 10H", ""),
            ("7S 8H", dec_rules.BONUS_IN_A_ROW),
            ("AS KH", dec_rules.BONUS_IN_A_ROW),
            ("AS 2H", dec_rules.BONUS_IN_A_ROW),
            ("KS 2H", ""),
            ("9S 4S", dec_rules.BONUS_SUITED),
            ("9S 4H", ""),
        ):
            with self.subTest(hand):
                self.assertEqual(dec_rules.bonus_for(cards(hand)), bonus)

    def test_each_choice_uses_the_same_shuffle(self):
        deck = dec_rules.shuffled_deck("server", "client", 4)

        stand = dec_rules.play_out("server", "client", 4, "stand")
        swap = dec_rules.play_out("server", "client", 4, "swap", 1)
        double = dec_rules.play_out("server", "client", 4, "double")

        self.assertEqual(stand["player_cards"], deck[:2])
        self.assertEqual(double["player_cards"], deck[:2])
        self.assertEqual(swap["player_cards"], [deck[0], deck[5]])
        for outcome in (stand, swap, double):
            self.assertEqual(outcome["dealer_cards"], deck[2:5])
            self.assertEqual(outcome["dealt_cards"], deck[:2])

    def test_invalid_choices_are_refused(self):
        for choice, index in (("fold", None), ("swap", None), ("swap", 2)):
            with self.subTest(choice=choice, index=index), self.assertRaises(ValueError):
                dec_rules.play_out("server", "client", 1, choice, index)
        self.assertEqual(parse_choice("swap-1"), ("swap", 1))
        self.assertEqual(parse_choice("swap-7"), ("swap", None))

    def test_prizes_scale_and_round_down_once(self):
        def prize(bet, units, **options):
            return dec_rules.prize_amount("10", "0.3", bet, units, **options)

        self.assertEqual(prize("0.3", 0), Decimal("10"))
        self.assertEqual(prize("0.4", 0), Decimal("13"))
        self.assertEqual(prize("0.4", 2), Decimal("13.33"))
        # Twice 13.33 would lose a hundredth.
        self.assertEqual(prize("0.4", 2, doubled=True), Decimal("26.66"))
        self.assertEqual(prize("0.5", 2, doubled=True), Decimal("33.33"))
        self.assertEqual(prize("0.3", 0, bonus=dec_rules.BONUS_SUITED), Decimal("15"))
        self.assertEqual(dec_rules.largest_prize("10", "0.3", "3", 0), Decimal("400"))


class DealerOddsTests(SimpleTestCase):
    def test_counted_dealer_hands_match_a_plain_count(self):
        """Deal every dealer hand for some starting hands and compare the totals."""
        for hand in ("AS AH", "2S 2H", "KS 9H", "AS 2S", "8S 7H", "3S 2H"):
            player = cards(hand)
            left = [item for item in dec_rules.card_deck() if item not in player]
            score = dec_rules.two_card_score(player)
            wins = sum(
                score > dec_rules.best_two_card_score(dealer) for dealer in combinations(left, 3)
            )
            ranks = [dec_rules.rank_value(item["rank"]) for item in player]
            with self.subTest(hand):
                self.assertEqual(dec_rules._winning_dealer_deals(*ranks, ranks), wins)

    def test_published_odds_are_pinned(self):
        report = dec_rules.best_play_report("1", 8)

        self.assertEqual(sum(weight for _name, _cards, weight in dec_rules.starting_hands()), 1326)
        self.assertEqual(report["win_probability"], Fraction(4588643, 10179260))
        self.assertAlmostEqual(float(report["average_prize_per_bet"]), 0.64532791, places=8)
        self.assertAlmostEqual(float(report["average_prize_per_hand"]), 0.75531593, places=8)
        self.assertAlmostEqual(float(report["average_bets_per_hand"]), 1.17043741, places=8)

    def test_the_advice_on_the_page_follows_the_published_strategy(self):
        report = dec_rules.best_play_report("1", 8)
        differs = set()
        for name, (choice, index, examples) in report["choices"].items():
            high, low = (item["rank"] for item in examples)
            guide = ("double", None) if (
                high == low
                or (high in "AK" and dec_rules.bonus_for(examples))
                or (high, low) == ("Q", "J")
            ) else ("swap", 1)
            if (choice, index) != guide:
                differs.add(name)

        self.assertEqual(differs, {
            "Q10 suited", "Q9 suited", "62", "62 suited", "52", "52 suited", "42", "42 suited", "32", "32 suited",
        })
        self.assertEqual(report["choices"]["Q10 suited"][0], "double")
        self.assertEqual(report["choices"]["Q9 suited"][0], "stand")
        # A two is worth keeping, because an ace next to it earns a bonus.
        self.assertEqual(report["choices"]["62"][:2], ("swap", 0))
        self.assertEqual(best_play_tip(dec_rules.published_strategy(report)), BEST_PLAY_TIP)
        self.assertEqual(best_play_tip({"double": []}), "")

    def test_played_hands_agree_with_the_odds(self):
        """Play the real shuffle many times with the published strategy."""
        rng = random.Random(5)
        wins = bets = prizes = 0
        hands = 6000
        for nonce in range(hands):
            seed = str(rng.random())
            choice, index = dec_rules.best_choice(dec_rules.opening_cards(seed, "c", nonce), "1", 8)
            outcome = dec_rules.play_out(seed, "c", nonce, choice, index)
            bets += 2 if choice == "double" else 1
            if outcome["won"]:
                wins += 1
                prizes += dec_rules.prize_amount(
                    "1", "1", "1", 8, bonus=outcome["bonus"], doubled=choice == "double",
                )
        self.assertAlmostEqual(wins / hands, 0.4508, delta=0.025)
        self.assertAlmostEqual(float(prizes) / bets, 0.6453, delta=0.05)


class DealerGameTestCase(TestCase):
    """A funded table whose payments are replaced by stand-ins."""

    def setUp(self):
        self.player, address = self.create_player("dealer-player", "mhQ1mhr8qfehuNn6oCdXUyH9LkddAnnch2")
        self.instance = DecPokerGameInstance.objects.create(
            creator=self.player,
            manager_account=self.player,
            network_mode="testnet",
            title="Two Step Table",
            reward_asset_name="TWOSTEP",
            reward_asset_units=2,
            reward_supply=Decimal("10000"),
            entry_fee_evr=Decimal("0.5"),
            reward_per_win=Decimal("10"),
            system_fee_address="site-address",
            wager_treasury_bps=2500,
            vault_profile=WalletProfile.objects.create(
                wallet=address.wallet, address=address, network_mode="testnet", name="Vault", is_main=True,
            ),
            profile_tag_asset_name="TWOSTEP#ANT",
            profile_tag_txid="tag",
            active_house_rule=DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE,
            status=DecPokerGameInstance.STATUS_ACTIVE,
            is_active=True,
        )
        self.sent = []
        self.bet_confirmations = 1
        self.vault_balance = Decimal("10000")
        # Queue exceptions here to make the next payments fail.
        self.outcomes = []
        for name, stand_in in {
            "_active_dec_policy": lambda *_args, **_kwargs: SimpleNamespace(id=1),
            "_pause_instance_for_insufficient_reward_reserve": lambda *_args: self.vault_balance,
            "_primary_address_and_wif": lambda user, _mode: (f"address-{user.pk}", "wif"),
            "build_evr_payment": lambda address, outputs: {"raw_tx": ("bet", address, outputs)},
            "create_raw_asset_transfer_transaction": lambda **kwargs: {"raw_tx": ("prize", kwargs)},
            "sign_and_broadcast_raw_transaction": self.broadcast,
            "require_evr_with_fees": lambda *_args: None,
            "check_spend": self.check_spend,
            "_confirmations": lambda _txid: self.bet_confirmations,
            "broadcast_dec_stage": self.publish,
        }.items():
            patcher = patch.object(dec_hands, name, side_effect=stand_in)
            setattr(self, f"mock_{name.strip('_')}", patcher.start())
            self.addCleanup(patcher.stop)
        self.checked = []
        self.published = []

    def create_player(self, name, address):
        user = get_user_model().objects.create_user(username=name, password="test-password")
        wallet = UserWallet.objects.create(user=user, entropy=name, passphrase="")
        return user, WalletAddress.objects.create(
            wallet=wallet, network_mode="testnet", address=address, wif="vault-wif",
            account=0, index=0, is_change=False,
        )

    def broadcast(self, raw_tx, wif_keys):
        # raw_tx is what the stand-in builders made, turned into text by the caller.
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        self.sent.append(raw_tx)
        return f"{len(self.sent):064x}"

    def check_spend(self, user, amount):
        self.checked.append((user, amount))

    def publish(self, _instance, stage, _player, payload):
        self.published.append((stage, payload))
        return {"status": "broadcasted", "txid": f"event-{len(self.published)}"}

    def use_seed(self, matches):
        """Give the table a seed whose next hand passes the test."""
        self.instance.refresh_from_db()
        for number in range(20000):
            seed = f"seed-{number}"
            if matches(lambda choice, index=None: dec_rules.play_out(
                seed, "lucky", self.instance.next_hand_nonce, choice, index,
            )):
                DecPokerGameInstance.objects.filter(pk=self.instance.pk).update(
                    active_server_seed_secret=seed, active_server_seed_hash=_sha256_hex(seed),
                    hand_cooldown_until=None,
                )
                self.instance.refresh_from_db()
                return seed
        self.fail("No seed gives this hand.")

    def deal(self, bet="0.5", key=None, player=None):
        # The table's pause between hands counts from the last hand.
        DecPokerHand.objects.update(created_at=timezone.now() - timedelta(hours=1))
        DecPokerGameInstance.objects.filter(pk=self.instance.pk).update(hand_cooldown_until=None)
        self.instance.refresh_from_db()
        return dec_hands.deal_dec_poker_hand(player or self.player, self.instance, bet, "lucky", key)

    def events(self, hand):
        return list(hand.payout_ledger_entries.order_by("sequence").values_list("event_type", flat=True))

    def assert_checks_out(self, hand):
        hand = DecPokerHand.objects.get(pk=hand.pk)
        self.assertTrue(verify_dec_poker_hand(hand)["is_valid"], verify_dec_poker_hand(hand))
        self.assertTrue(verify_dec_poker_payout_ledger(hand)["is_valid"])


class DealerFeeTests(DealerGameTestCase):
    """Players cover the network fees of their own hands."""

    def test_the_winner_pays_the_network_fee_for_the_prize(self):
        self.use_seed(lambda play: play("stand")["won"])
        dec_hands.choose_dec_poker_hand(self.deal(), "stand")

        self.assertEqual(self.mock_create_raw_asset_transfer_transaction.call_args.kwargs["fee_address"], f"address-{self.player.pk}")
        self.assertEqual(self.mock_sign_and_broadcast_raw_transaction.call_args.kwargs["wif_keys"], ["vault-wif", "wif"])

    def test_a_prize_never_goes_out_without_its_bet(self):
        """Someone could take back a bet that is not in a block yet, and still keep the prize."""
        self.bet_confirmations = 0
        coins = []
        self.mock_create_raw_asset_transfer_transaction.side_effect = lambda **kwargs: {
            "raw_tx": ("prize", kwargs), "inputs": coins,
        }
        self.use_seed(lambda play: play("double")["won"])
        hand = self.deal()
        with patch.object(dec_hands, "RPC") as rpc:
            rpc.getrawtransaction.side_effect = lambda txid, _verbose: {"vin": [
                {"txid": hand.spend_txid if txid != hand.spend_txid else "older"},
            ]}
            hand = dec_hands.choose_dec_poker_hand(hand, "double")
            self.assertEqual((hand.reward_status, len(self.sent)), ("due", 2))

            # The change of the second bet, which was paid with the change of the first.
            coins.append({"txid": hand.double_txid, "vout": 1})
            DecPokerHand.objects.update(last_step_at=timezone.now() - timedelta(minutes=5))
            dec_hands.finish_waiting_hands()
        hand.refresh_from_db()
        self.assertEqual((hand.reward_status, len(self.sent)), ("sent", 3))
        self.assertEqual(
            self.mock_create_raw_asset_transfer_transaction.call_args.kwargs["spend_from"],
            [hand.spend_txid, hand.double_txid],
        )

    def test_a_prize_the_network_lost_waits_for_a_person(self):
        self.use_seed(lambda play: play("stand")["won"])
        hand = dec_hands.choose_dec_poker_hand(self.deal(), "stand")
        DecPokerHand.objects.update(settled_at=timezone.now() - timedelta(hours=2))
        with patch.object(dec_hands, "lookup_transaction", return_value="found"):
            self.assertEqual(dec_hands.hold_lost_prizes(), 0)
        with patch.object(dec_hands, "lookup_transaction", return_value=dec_hands.TRANSACTION_ABSENT):
            self.assertEqual(dec_hands.hold_lost_prizes("mainnet"), 0)
            self.assertEqual(dec_hands.hold_lost_prizes("testnet"), 1)
        hand.refresh_from_db()
        self.assertEqual(hand.settlement_status, "reconciliation_required")

    def test_a_table_stays_on_its_network(self):
        hand = self.deal()
        page = reverse("dec_poker_instance", args=[self.instance.pk])
        stranger = get_user_model().objects.create_user("stranger")
        with using_network_mode("mainnet"):
            with self.assertRaisesMessage(ValueError, "other network"):
                dec_hands.deal_dec_poker_hand(self.player, self.instance, "0.5", "lucky")
        with patch("Settings.middleware.site_network", return_value="mainnet"):
            self.client.force_login(stranger)
            self.assertGreaterEqual(self.client.get(page).status_code, 400)
            self.client.force_login(self.player)
            self.assertContains(self.client.get(page), 'name="choice"')
            with using_network_mode("mainnet"):
                dec_hands.choose_dec_poker_hand(hand, "stand")
            self.assertNotIn(b'value="play_hand"', self.client.get(page).content)
        hand.refresh_from_db()
        self.assertEqual(hand.settlement_status, "settled")

    def test_no_hand_starts_without_evr_for_its_fees(self):
        self.mock_require_evr_with_fees.side_effect = InsufficientFeeBalance("You need about 0.53 EVR")
        with self.assertRaisesMessage(ValueError, "You need about 0.53 EVR"):
            self.deal()
        self.assertFalse(DecPokerHand.objects.exists())
        self.assertEqual(self.sent, [])

    def test_a_double_without_evr_for_its_fees_leaves_the_choice_open(self):
        hand = self.deal()
        self.mock_require_evr_with_fees.side_effect = InsufficientFeeBalance("You need about 0.53 EVR")
        with self.assertRaisesMessage(ValueError, "You need about 0.53 EVR"):
            dec_hands.choose_dec_poker_hand(hand, "double")
        hand.refresh_from_db()
        self.assertEqual(hand.settlement_status, "awaiting_choice")
        self.assertEqual(len(self.sent), 1)

    def test_a_prize_waits_for_the_winner_to_have_evr(self):
        self.use_seed(lambda play: play("stand")["won"])
        hand = self.deal()
        self.outcomes = [InsufficientFeeBalance("Insufficient EVR for fees.")]
        hand = dec_hands.choose_dec_poker_hand(hand, "stand")

        shown = describe_dec_poker_hand(hand)
        self.assertTrue(shown["prize_needs_evr"])
        self.assertIn("Add a little EVR", result_felt(shown, "10 TWOSTEP")["note"])

        DecPokerHand.objects.update(last_step_at=timezone.now() - timedelta(minutes=5))
        self.assertEqual(dec_hands.finish_waiting_hands()["paid"], 1)
        hand.refresh_from_db()
        self.assertEqual((hand.settlement_status, hand.settlement_error), ("settled", ""))
        self.assertFalse(describe_dec_poker_hand(hand)["prize_needs_evr"])


class DealerSettlementTests(DealerGameTestCase):
    def test_stand_and_lose(self):
        self.use_seed(lambda play: not play("stand")["won"])
        hand = self.deal()
        self.assertEqual(hand.settlement_status, "awaiting_choice")

        hand = dec_hands.choose_dec_poker_hand(hand, "stand")

        self.assertEqual((hand.settlement_status, hand.result, hand.wager_evr), ("settled", "lose", Decimal("0.5")))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.events(hand), ["wager_accepted", "wager_spend_settled", "choice_made", "hand_resolved"])
        self.assertEqual([stage for stage, _payload in self.published], ["game_spend_recorded"])
        self.assertEqual(self.checked, [(self.player, Decimal("0.5"))])
        self.assert_checks_out(hand)

    def test_swap_uses_the_next_card_and_pays_the_bonus(self):
        self.use_seed(lambda play: (
            play("swap", 0)["bonus"] == dec_rules.BONUS_SUITED and not play("stand")["won"]
        ))
        hand = dec_hands.choose_dec_poker_hand(self.deal("1"), "swap", 0)

        self.assertEqual(hand.reward_amount, Decimal("30"))
        self.assertEqual(hand.player_cards[1], hand.dealt_cards[1])
        self.assertNotEqual(hand.player_cards[0], hand.dealt_cards[0])
        self.assertEqual(self.checked, [(self.player, Decimal("1"))])
        self.assert_checks_out(hand)

    def test_double_pays_a_second_bet_and_twice_the_prize(self):
        self.use_seed(lambda play: play("double")["bonus"] == dec_rules.BONUS_HIGH_PAIR)
        hand = self.deal("1")
        hand = dec_hands.choose_dec_poker_hand(hand, "double")

        self.assertEqual(hand.wager_evr, Decimal("2"))
        self.assertEqual(hand.reward_amount, Decimal("80"))
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.checked, [(self.player, Decimal("1"))] * 2)
        self.assertEqual(self.events(hand), [
            "wager_accepted", "wager_spend_settled", "choice_made",
            "double_spend_settled", "hand_resolved", "reward_payout_settled",
        ])
        stage, spend = self.published[0]
        self.assertEqual((stage, spend["wager_evr"], spend["double_txid"]), (
            "game_spend_recorded", "2.00000000", hand.double_txid,
        ))
        self.assert_checks_out(hand)

    def test_bets_are_split_between_the_site_and_the_vault(self):
        self.deal("1")

        address, outputs = self.mock_build_evr_payment.call_args.args
        self.assertEqual(address, f"address-{self.player.pk}")
        self.assertEqual(outputs, {
            "site-address": Decimal("0.25"), self.instance.vault_profile.address.address: Decimal("0.75"),
        })

    def test_a_double_that_was_not_paid_is_played_as_stand(self):
        self.use_seed(lambda play: play("stand")["won"] and not play("stand")["bonus"])
        hand = self.deal()
        self.outcomes = [InsufficientSpendableBalance("Not enough EVR.")]

        hand = dec_hands.choose_dec_poker_hand(hand, "double")

        self.assertEqual((hand.settlement_status, hand.choice, hand.double_status), ("settled", "stand", "failed"))
        self.assertEqual((hand.wager_evr, hand.reward_amount), (Decimal("0.5"), Decimal("10")))
        self.assertIn("double_not_paid", self.events(hand))
        self.assert_checks_out(hand)

    def test_an_uncertain_double_is_held_and_never_sent_again(self):
        self.use_seed(lambda play: play("stand")["won"])
        hand = self.deal()
        self.outcomes = [BroadcastUncertain("No answer.", txid="d" * 64)]

        hand = dec_hands.choose_dec_poker_hand(hand, "double")

        self.assertEqual(hand.settlement_status, "reconciliation_required")
        self.assertEqual((hand.double_txid, hand.wager_evr), ("d" * 64, Decimal("1")))
        self.assertGreater(hand.reserved_reward, 0)
        dec_hands.choose_dec_poker_hand(hand, "double")
        DecPokerHand.objects.update(last_step_at=timezone.now() - timedelta(hours=5))
        dec_hands.finish_waiting_hands()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.published, [])

    def test_a_bet_that_was_not_paid_ends_the_hand(self):
        seed = self.use_seed(lambda play: play("stand")["won"])
        self.outcomes = [ValueError("The node refused it.")]

        with self.assertRaisesRegex(ValueError, "not paid"):
            self.deal()

        hand = DecPokerHand.objects.get()
        self.assertEqual((hand.settlement_status, hand.reward_amount, hand.reserved_reward), ("failed", 0, 0))
        self.instance.refresh_from_db()
        self.assertNotEqual(self.instance.active_server_seed_secret, seed)
        self.assertEqual(self.deal().settlement_status, "awaiting_choice")

    def test_an_uncertain_bet_is_held(self):
        self.outcomes = [BroadcastUncertain("No answer.", txid="e" * 64)]

        with self.assertRaisesRegex(ValueError, "on hold"):
            self.deal(key="same-bet")

        self.assertEqual(DecPokerHand.objects.get().settlement_status, "reconciliation_required")
        with self.assertRaisesRegex(ValueError, "reconciliation"):
            self.deal(key="same-bet")
        self.assertEqual(self.sent, [])

    def test_a_refused_prize_is_tried_again_but_an_uncertain_one_is_not(self):
        self.use_seed(lambda play: play("stand")["won"])
        hand = self.deal()
        self.outcomes = [ValueError("Vault is busy.")]
        hand = dec_hands.choose_dec_poker_hand(hand, "stand")
        self.assertEqual((hand.settlement_status, hand.reward_status), ("settling", "due"))

        DecPokerHand.objects.update(last_step_at=timezone.now() - timedelta(minutes=2))
        self.outcomes = [BroadcastUncertain("No answer.")]
        dec_hands.finish_waiting_hands()
        hand.refresh_from_db()
        self.assertEqual((hand.settlement_status, hand.reward_status), ("reconciliation_required", "uncertain"))

        DecPokerHand.objects.update(last_step_at=timezone.now() - timedelta(hours=2))
        dec_hands.finish_waiting_hands()
        self.assertEqual(len(self.sent), 1)

    def test_a_payment_cut_off_by_a_restart_is_held(self):
        hand = self.deal()
        DecPokerHand.objects.filter(pk=hand.pk).update(
            settlement_status="settling", choice="double", double_status="sending",
            last_step_at=timezone.now() - timedelta(hours=1),
        )

        self.assertEqual(dec_hands.finish_waiting_hands()["held"], 1)

        hand.refresh_from_db()
        self.assertEqual((hand.settlement_status, hand.double_status), ("reconciliation_required", "uncertain"))
        self.assertEqual(hand.wager_evr, Decimal("1"))

    def test_repeated_requests_change_nothing(self):
        self.use_seed(lambda play: play("double")["won"])
        hand = self.deal(key="once")
        self.assertEqual(self.deal(key="once").pk, hand.pk)
        self.assertEqual(len(self.sent), 1)

        # All three requests loaded the hand before any of them finished.
        stale = [DecPokerHand.objects.get(pk=hand.pk) for _request in range(3)]
        for request, choice in zip(stale, ("double", "double", "stand")):
            dec_hands.choose_dec_poker_hand(request, choice)

        self.assertEqual(len(self.sent), 3)
        hand.refresh_from_db()
        self.assertEqual((hand.choice, hand.wager_evr), ("double", Decimal("1")))
        self.assertEqual(self.deal(key="once").pk, hand.pk)

    def test_bet_limits(self):
        for bet in ("0.4", "5.00000001", "-1", "nan", "1e40", "abc", "0.123456789"):
            with self.subTest(bet), self.assertRaises(ValueError):
                self.deal(bet)
        self.assertEqual(DecPokerHand.objects.count(), 0)
        self.assertEqual(self.deal("5").reserved_reward, Decimal("400"))

    def test_the_spending_limit_can_stop_a_bet_and_a_double(self):
        self.mock_check_spend.side_effect = ValueError("You reached your limit.")
        with self.assertRaisesRegex(ValueError, "limit"):
            self.deal()
        self.assertEqual(self.sent, [])

        self.mock_check_spend.side_effect = self.check_spend
        hand = self.deal()
        self.mock_check_spend.side_effect = ValueError("You reached your limit.")
        with self.assertRaisesRegex(ValueError, "limit"):
            dec_hands.choose_dec_poker_hand(hand, "double")
        hand.refresh_from_db()
        self.assertEqual(hand.settlement_status, "awaiting_choice")
        self.assertEqual(dec_hands.choose_dec_poker_hand(hand, "stand").wager_evr, Decimal("0.5"))

    def test_every_open_hand_keeps_its_largest_prize_in_reserve(self):
        other, _address = self.create_player("second-player", "mnnU7V6W4Kk2XQsSTSWQyyyZpwShuyNNcU")
        self.vault_balance = Decimal("100")
        self.deal("1")
        self.assertEqual(dec_hands.reserved_rewards(self.instance), Decimal("80"))

        with self.assertRaisesRegex(ValueError, "can't cover"):
            self.deal("0.5", player=other)
        self.assertEqual(len(self.sent), 1)

        self.vault_balance = Decimal("120")
        self.assertEqual(self.deal("0.5", player=other).settlement_status, "awaiting_choice")

    def test_the_pause_between_hands_stops_a_bet_before_it_is_paid(self):
        self.instance.hand_cooldown_until = timezone.now() + timedelta(seconds=60)
        self.instance.save()

        with self.assertRaisesRegex(ValueError, "reconciliation buffer"):
            dec_hands.deal_dec_poker_hand(self.player, self.instance, "0.5", "lucky")

        self.assertEqual((self.sent, DecPokerHand.objects.count()), ([], 0))

    def test_one_open_hand_per_player(self):
        hand = self.deal()
        with self.assertRaisesRegex(ValueError, "already have a hand"):
            self.deal()
        hand.pk, hand.idempotency_key = None, "copy"
        hand.settlement_id = uuid.uuid4()
        with self.assertRaises(IntegrityError), transaction.atomic():
            hand.save(force_insert=True)


class DealerTimeoutTests(DealerGameTestCase):
    def expire(self):
        DecPokerHand.objects.update(choose_by=timezone.now() - timedelta(seconds=1))

    def test_a_hand_without_a_choice_stands(self):
        hand = self.deal()
        self.assertEqual(dec_hands.finish_waiting_hands()["waiting"], 1)
        self.assertAlmostEqual(
            (hand.choose_by - timezone.now()).total_seconds(), DEC_CHOICE_SECONDS, delta=20,
        )
        self.expire()

        out = StringIO()
        call_command("finish_dealer_hands", network="testnet", stdout=out)

        hand.refresh_from_db()
        self.assertIn("stood 1", out.getvalue())
        self.assertEqual((hand.settlement_status, hand.choice), ("settled", "stand"))
        self.assertTrue(hand.chosen_automatically)
        self.assert_checks_out(hand)

    def test_a_late_choice_stands(self):
        self.deal()
        self.expire()

        hand = dec_hands.choose_dec_poker_hand(DecPokerHand.objects.get(), "double")

        self.assertEqual((hand.choice, hand.wager_evr), ("stand", Decimal("0.5")))
        self.assertTrue(hand.chosen_automatically)

    def test_visiting_the_table_finishes_waiting_hands(self):
        self.deal()
        self.expire()
        visitor = get_user_model().objects.create_user(username="visitor", password="test-password")
        self.client.force_login(visitor)

        self.client.get(reverse("dec_poker_instance", args=[self.instance.pk]))

        self.assertEqual(DecPokerHand.objects.get().settlement_status, "settled")


class DealerHiddenCardTests(DealerGameTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.player)
        confirm_password_recently(self.client)
        self.url = reverse("dec_poker_instance", args=[self.instance.pk])

    def test_nothing_about_the_hidden_cards_leaves_before_the_choice(self):
        seed = self.use_seed(lambda play: True)
        response = self.client.post(
            self.url, {"action": "play_hand", "wager_evr": "0.5", "client_seed": "lucky"}, follow=True,
        )
        hand = DecPokerHand.objects.get()
        hidden = dec_rules.shuffled_deck(seed, "lucky", hand.fairness_nonce)[2:6]
        self.assertContains(response, 'name="choice"', count=4)
        self.assertContains(response, "is-deal")

        verify = reverse("dec_poker_hand_verify", args=[hand.pk])
        pages = [
            response,
            self.client.get(self.url),
            self.client.get(verify, follow=True),
            self.client.get(f"{verify}?format=json"),
            self.client.get(reverse("dec_poker_lobby")),
            self.client.post(self.url, {"action": "choose", "hand_id": hand.pk, "choice": "peek"}, follow=True),
            self.client.post(self.url, {"action": "play_hand", "wager_evr": "0.5"}, follow=True),
        ]
        for page in pages:
            text = page.content.decode()
            self.assertNotIn(seed, text)
            self.assertNotIn(hand.fairness_digest, text)
            for item in hidden:
                self.assertNotIn(card_name(item), text)
        self.assertEqual(pages[3].status_code, 409)
        self.assertEqual(self.published, [])

        hand.refresh_from_db()
        self.assertEqual((hand.dealer_cards, hand.result, hand.server_seed_revealed), ([], "", ""))
        self.assertNotIn("dealer_score", hand.outcome_detail)
        ledger = str(list(hand.payout_ledger_entries.values()))
        self.assertNotIn(seed, ledger)
        self.assertNotIn(seed, str(list(self.instance.__class__.objects.values())))
        with self.assertRaises(HandStillOpen):
            verify_dec_poker_hand(hand)

    def test_another_player_sees_neither_the_hand_nor_its_cards(self):
        self.deal()
        hand = DecPokerHand.objects.get()
        visitor = get_user_model().objects.create_user(username="visitor", password="test-password")
        self.client.force_login(visitor)
        confirm_password_recently(self.client)

        page = self.client.get(self.url)

        self.assertNotContains(page, 'name="choice"')
        self.assertContains(page, "No hands played at this table yet.")
        self.assertEqual(self.client.post(
            self.url, {"action": "choose", "hand_id": hand.pk, "choice": "stand"},
        ).status_code, 404)

    def test_staff_cannot_read_the_seed_of_an_open_hand(self):
        hand = self.deal()
        request = RequestFactory().get("/")
        request.user = get_user_model().objects.create_superuser("boss", password="test-password")
        fields = str(admin_site._registry[DecPokerHand].get_fieldsets(request, hand))

        self.assertNotIn("server_seed_secret", fields)

    def test_the_seed_changes_when_the_hand_is_dealt(self):
        seed = self.use_seed(lambda play: True)
        hand = self.deal()

        self.instance.refresh_from_db()
        self.assertEqual(hand.server_seed_hash, _sha256_hex(seed))
        self.assertNotEqual(self.instance.active_server_seed_hash, hand.server_seed_hash)

    def test_each_choice_can_be_made_on_the_page(self):
        for value in ("stand", "swap-0", "swap-1", "double"):
            with self.subTest(value):
                hand = self.deal()
                page = self.client.post(
                    self.url, {"action": "choose", "hand_id": hand.pk, "choice": value}, follow=True,
                )
                self.assertContains(page, "is-reveal")
                self.assertNotContains(self.client.get(self.url), "is-reveal")
                verify = self.client.get(reverse("dec_poker_hand_verify", args=[hand.pk]))
                self.assertContains(verify, "Everything matches.")

    def test_only_paying_choices_ask_for_the_password(self):
        hand = self.deal()
        self.client.logout()
        self.client.force_login(self.player)

        self.client.post(self.url, {"action": "choose", "hand_id": hand.pk, "choice": "double"})
        hand.refresh_from_db()
        self.assertEqual(hand.settlement_status, "awaiting_choice")

        self.client.post(self.url, {"action": "choose", "hand_id": hand.pk, "choice": "stand"})
        hand.refresh_from_db()
        self.assertEqual(hand.settlement_status, "settled")


class DealerPolicyTests(DealerGameTestCase):
    def old_policy(self):
        """The policy as the first rule version published it."""
        policy = ensure_dec_poker_payout_policy(self.instance)
        table = {
            **policy.payout_table,
            "schema_version": 1,
            "game_rule_version": dec_rules.RULE_VERSION_1,
            "expected_return": {"currency": "TWOSTEP", "amount_per_wager": "3.40984394"},
        }
        with connection.cursor() as cursor:
            for operation in ("update", "delete"):
                cursor.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name=%s", [
                    DecPokerPayoutPolicy._meta.db_table,
                ])
                names = [row[0] for row in cursor.fetchall()]
                for name in names:
                    cursor.execute(f'DROP TRIGGER "{name}"')
        DecPokerPayoutPolicy.objects.filter(pk=policy.pk)._raw_delete("default")
        self.instance.refresh_from_db()
        old = DecPokerPayoutPolicy(**{
            field.attname: getattr(policy, field.attname)
            for field in policy._meta.concrete_fields if field.name != "id"
        })
        old.payout_table = table
        old.game_rule_version = dec_rules.RULE_VERSION_1
        old.policy_hash = "1" * 64
        old.win_probability_numerator, old.win_probability_denominator = 7101, 20825
        old.save(force_insert=True)
        DecPokerGameInstance.objects.filter(pk=self.instance.pk).update(active_payout_policy=old)
        self.instance.refresh_from_db()
        return old

    def test_an_existing_table_gets_a_new_policy_version(self):
        old = self.old_policy()

        new = ensure_dec_poker_payout_policy(self.instance)

        self.assertEqual((old.version, new.version), (1, 2))
        self.assertEqual(new.game_rule_version, dec_rules.RULE_VERSION_2)
        old.refresh_from_db()
        self.assertEqual(old.game_rule_version, dec_rules.RULE_VERSION_1)
        self.assertEqual(ensure_dec_poker_payout_policy(self.instance).pk, new.pk)

    def test_old_hands_verify_under_their_own_rules(self):
        old = self.old_policy()
        drawn = _draw_simple_poker_hand("old-seed", "old-client", 9)
        won = drawn["result"] == "win"
        hand = DecPokerHand.objects.create(
            game_instance=self.instance, player=self.player, payout_policy=old, payout_policy_version=1,
            payout_policy_hash=old.policy_hash, payout_policy_snapshot=_payout_policy_snapshot(old),
            wager_evr=Decimal("2"), reward_amount=Decimal("10") if won else 0, result=drawn["result"],
            player_cards=drawn["player_cards"], dealer_cards=drawn["dealer_cards"],
            outcome_detail={"house_rule": drawn["house_rule"]}, client_seed="old-client",
            server_seed_hash=_sha256_hex("old-seed"), server_seed_revealed="old-seed", fairness_nonce=9,
            fairness_digest=drawn["fairness_digest"], spend_txid="a" * 64,
        )
        ensure_dec_poker_payout_policy(self.instance)

        self.assertTrue(verify_dec_poker_hand(hand)["is_valid"])
        self.client.force_login(self.player)
        page = self.client.get(reverse("dec_poker_hand_verify", args=[hand.pk]))
        self.assertContains(page, "Everything matches.")
        self.assertNotContains(page, "The prize is right")
        dec_hands.finish_waiting_hands()
        hand.refresh_from_db()
        self.assertEqual(hand.settlement_status, "settled")

    def test_a_changed_hand_fails_the_check(self):
        self.use_seed(lambda play: play("stand")["won"])
        hand = dec_hands.choose_dec_poker_hand(self.deal(), "stand")
        for field, value in (("reward_amount", Decimal("11")), ("choice", "double"), ("result", "lose")):
            changed = DecPokerHand.objects.get(pk=hand.pk)
            setattr(changed, field, value)
            with self.subTest(field):
                self.assertFalse(verify_dec_poker_hand(changed)["is_valid"])

    def test_the_policy_states_the_whole_game(self):
        policy = ensure_dec_poker_payout_policy(self.instance)
        table = policy.payout_table

        self.assertEqual(table["game_rule_version"], "dec_poker_payout_v2")
        self.assertFalse(table["bonuses_stack"])
        self.assertEqual(table["payout"]["cap_amount"], "400.00000000")
        self.assertEqual(table["wager"]["maximum_amount"], "5.00000000")
        self.assertTrue(table["strategy"]["objective"])
        self.assertEqual(table["choices"]["when_time_runs_out"], "stand")

    def test_records_still_cannot_be_changed(self):
        """The migration must not lose the triggers that protect the ledger and policies."""
        hand = dec_hands.choose_dec_poker_hand(self.deal(), "stand")
        for queryset in (
            DecPokerPayoutLedgerEntry.objects.filter(hand=hand),
            DecPokerPayoutPolicy.objects.filter(pk=hand.payout_policy_id),
        ):
            table = queryset.model._meta.db_table
            with self.subTest(table), self.assertRaises(DatabaseError), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(f'UPDATE "{table}" SET id = id')

    def test_a_channel_event_must_name_the_second_bet(self):
        hand = self.deal()
        event = SimpleNamespace(stage="game_spend_recorded")
        hand = dec_hands.choose_dec_poker_hand(hand, "double")
        context = self.published[0][1]

        self.assertEqual(_hand_mismatches(hand, event, context), [])
        self.assertEqual(_hand_mismatches(hand, event, {**context, "double_txid": ""}), ["double_txid"])


class PracticeTests(TestCase):
    def setUp(self):
        self.player = get_user_model().objects.create_user(username="newcomer", password="test-password")
        self.client.force_login(self.player)
        self.url = reverse("dec_poker_practice")

    def use_hand(self, matches):
        """Make the next practice hand one that passes the test."""
        for number in range(20000):
            seed = f"practice-{number}"
            if matches(lambda choice, index=None: dec_rules.play_out(
                seed, practice.CLIENT_SEED, practice.NONCE, choice, index,
            )):
                patcher = patch.object(practice.secrets, "token_hex", return_value=seed)
                patcher.start()
                self.addCleanup(patcher.stop)
                return seed
        self.fail("No seed gives this hand.")

    def chips(self):
        return PracticeBankroll.objects.get(player=self.player).chips

    def test_practice_needs_no_table_wallet_or_password(self):
        with (
            patch("Listings.dec_hands.check_spend") as limit,
            patch("Listings.dec_hands.sign_and_broadcast_raw_transaction") as payment,
            patch("Wallet.rpc.RPC") as node,
        ):
            page = self.client.get(self.url)
            self.assertContains(page, "Practice: pretend chips only")
            self.assertContains(self.client.get(reverse("dec_poker_lobby")), self.url)
            for value in ("stand", "swap-1", "double"):
                page = self.client.post(self.url, {"action": "play_hand", "bet": "20"}, follow=True)
                self.assertContains(page, 'name="choice"', count=4)
                hand = PracticeHand.objects.get(is_open=True)
                page = self.client.post(
                    self.url, {"action": "choose", "hand_id": hand.pk, "choice": value}, follow=True,
                )
                self.assertContains(page, "is-reveal")
        limit.assert_not_called()
        payment.assert_not_called()
        self.assertEqual(node.mock_calls, [])
        self.assertEqual(PracticeHand.objects.filter(is_open=False).count(), 3)
        self.assertEqual(DecPokerHand.objects.count(), 0)
        self.assertEqual(DecPokerPayoutLedgerEntry.objects.count(), 0)

    def test_chips_follow_the_same_prize_rules(self):
        self.use_hand(lambda play: play("double")["bonus"] == dec_rules.BONUS_HIGH_PAIR)
        hand = practice.deal_practice_hand(self.player, 40)
        self.assertEqual(self.chips(), 960)

        hand = practice.choose_practice_hand(hand, "double")

        # 30 chips for each 20 bet, twice for the double and twice for the pair.
        self.assertEqual((hand.bet, hand.prize, self.chips()), (80, 240, 1160))

    def test_hidden_practice_cards_stay_hidden(self):
        seed = self.use_hand(lambda play: True)
        page = self.client.post(self.url, {"action": "play_hand", "bet": "20"}, follow=True).content.decode()

        self.assertNotIn(seed, page)
        for item in dec_rules.shuffled_deck(seed, practice.CLIENT_SEED, practice.NONCE)[2:6]:
            self.assertNotIn(card_name(item), page)

    def test_one_open_hand_and_one_result(self):
        self.use_hand(lambda play: play("stand")["won"] and not play("stand")["bonus"])
        hand = practice.deal_practice_hand(self.player, 20)
        with self.assertRaises(practice.PracticeError):
            practice.deal_practice_hand(self.player, 20)
        self.assertEqual(self.chips(), 980)

        stale = PracticeHand.objects.get(pk=hand.pk)
        practice.choose_practice_hand(hand, "stand")
        practice.choose_practice_hand(stale, "double")

        self.assertEqual(self.chips(), 1010)

    def test_a_double_without_enough_chips_leaves_the_hand_open(self):
        hand = practice.deal_practice_hand(self.player, 20)
        PracticeBankroll.objects.update(chips=10)

        with self.assertRaises(practice.PracticeError):
            practice.choose_practice_hand(hand, "double")

        self.assertTrue(PracticeHand.objects.get().is_open)
        self.assertFalse(practice.choose_practice_hand(PracticeHand.objects.get(), "stand").is_open)

    def test_refill_only_when_low(self):
        practice.bankroll_for(self.player)
        with self.assertRaises(practice.PracticeError):
            practice.refill_practice_chips(self.player)
        PracticeBankroll.objects.update(chips=15)

        self.client.post(self.url, {"action": "refill"})

        self.assertEqual(self.chips(), 1000)

    def test_bad_bets_and_other_peoples_hands(self):
        for bet in ("", "19", "201", "20.5", "abc"):
            with self.subTest(bet), self.assertRaises(practice.PracticeError):
                practice.deal_practice_hand(self.player, bet)
        other = get_user_model().objects.create_user(username="other", password="test-password")
        hand = practice.deal_practice_hand(other, 20)
        response = self.client.post(self.url, {"action": "choose", "hand_id": hand.pk, "choice": "stand"})
        self.assertEqual(response.status_code, 404)


class DoublePaymentCoinTests(SimpleTestCase):
    def build(self, change):
        with (
            patch.object(dec_payments, "create_raw_evr_transaction", side_effect=InsufficientSpendableBalance("no")),
            patch.object(dec_payments, "_own_unconfirmed_utxos", return_value=change),
            patch.object(dec_payments, "_get_address_utxos", return_value=[]),
            patch.object(dec_payments, "_mempool_spent_outpoints", return_value=set()),
            patch.object(dec_payments, "_is_evr_utxo", return_value=True),
            patch.object(dec_payments, "_resolve_fee_satoshis", return_value=1000),
            patch.object(dec_payments, "_estimate_signed_tx_size_bytes", return_value=200),
            patch.object(dec_payments, "create_raw_transaction", side_effect=lambda *args: args),
        ):
            return dec_payments.build_evr_payment("me", {"site": Decimal("1"), "vault": Decimal("1")})

    def test_a_second_bet_may_spend_the_players_own_change(self):
        inputs, outputs = self.build([
            {"txid": "a" * 64, "outputIndex": 1, "vout": 1, "satoshis": 500000000, "script": "00"},
        ])["raw_tx"]

        self.assertEqual(len(inputs), 1)
        self.assertEqual(Decimal(str(outputs["me"])), Decimal("2.99999"))

    def test_without_change_the_payment_is_refused(self):
        with self.assertRaises(InsufficientSpendableBalance):
            self.build([])


class DailyLimitTests(DealerGameTestCase):
    """The real limit, not the stand-in the other tests use."""

    def setUp(self):
        super().setUp()
        self.mock_check_spend.side_effect = check_spend
        set_daily_cap(self.player, Decimal("1"))

    def test_a_double_counts_once_and_stays_within_the_limit(self):
        self.use_seed(lambda play: not play("double")["won"])
        hand = dec_hands.choose_dec_poker_hand(self.deal("0.5"), "double")

        self.assertEqual(hand.wager_evr, Decimal("1.0"))
        self.assertEqual(limits_for(self.player)["spent"], Decimal("1"))

    def test_a_bet_waiting_for_a_choice_counts(self):
        hand = self.deal("1")

        self.assertEqual(limits_for(self.player)["spent"], Decimal("1"))
        with self.assertRaises(SpendingLimitReached):
            dec_hands.choose_dec_poker_hand(hand, "double")
        hand.refresh_from_db()
        self.assertEqual(hand.settlement_status, "awaiting_choice")

    def test_a_refused_bet_uses_up_nothing(self):
        with patch.object(dec_hands, "_claim_dec_poker_hand_slot", side_effect=ValueError("The table is pausing.")):
            with self.assertRaisesMessage(ValueError, "pausing"):
                self.deal("1")

        self.assertEqual(limits_for(self.player)["spent"], Decimal("0"))
        self.deal("1")


class InterruptedHandTests(DealerGameTestCase):
    def test_two_visitors_finishing_the_same_hand_pay_one_prize(self):
        self.use_seed(lambda play: play("stand")["won"])
        hand = self.deal()
        with patch.object(dec_hands, "_finish", side_effect=RuntimeError("stopped")):
            with self.assertRaises(RuntimeError):
                dec_hands.choose_dec_poker_hand(hand, "stand")
        DecPokerHand.objects.filter(pk=hand.pk).update(last_step_at=timezone.now() - timedelta(minutes=2))
        self.sent.clear()
        stale = dec_hands._reload(hand)

        dec_hands.finish_waiting_hands()
        dec_hands._finish(stale)

        self.assertEqual(len(self.sent), 1)
        hand.refresh_from_db()
        self.assertEqual((hand.settlement_status, hand.reward_status), ("settled", "sent"))
        self.assert_checks_out(hand)


class SpendLimitHookTests(SimpleTestCase):
    def test_the_dealer_game_uses_the_shared_limit(self):
        self.assertIs(dec_hands.check_spend, check_spend)
