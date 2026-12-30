import hashlib
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse
from API.channel_console_lib import DEFAULT_ALLOWED_STAGES
from API.unified_workflow_policy import (
    UNIFIED_WORKFLOW_CHANNEL_KEY,
    UNIFIED_WORKFLOW_CHANNEL_TAG,
    UNIFIED_WORKFLOW_POLICY_VERSION,
)

from API.models import MessageChannelPolicy
from Listings.models import (
    DecPokerGameInstance,
    DecPokerHand,
    DecPokerPayoutLedgerEntry,
    DecPokerPayoutPolicy,
)
from Listings.dec_display import describe_dec_poker_hand
from Listings.dec_service import (
    DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE,
    DEC_HOUSE_RULE_LEGACY,
    _append_dec_poker_ledger_entry,
    _deterministic_shuffled_deck,
    _draw_simple_poker_hand,
    _normalize_network_mode,
    _payout_policy_snapshot,
    _two_card_score,
    broadcast_dec_stage,
    ensure_shared_dec_channel,
    ensure_dec_poker_payout_policy,
    verify_dec_poker_hand,
    verify_dec_poker_payout_ledger,
)
from User.testing import confirm_password_recently
from Wallet.models import UserWallet, WalletAddress, WalletProfile


class DecPokerModelTests(TestCase):
    def test_game_instance_cooldown_defaults_to_thirty_seconds(self):
        field = DecPokerGameInstance._meta.get_field("hand_cooldown_seconds")

        self.assertEqual(field.default, 30)

    def test_two_card_score_prefers_pair(self):
        pair = _two_card_score([{"rank": "Q", "suit": "C"}, {"rank": "Q", "suit": "D"}])
        high = _two_card_score([{"rank": "A", "suit": "H"}, {"rank": "K", "suit": "S"}])
        self.assertGreater(pair, high)


class DecPokerHandChoicesTests(TestCase):
    def test_result_constants_are_stable(self):
        self.assertEqual(DecPokerHand.RESULT_WIN, "win")
        self.assertEqual(DecPokerHand.RESULT_LOSE, "lose")
        self.assertEqual(DecPokerHand.RESULT_PUSH, "push")


class DecPokerAdminControlTests(TestCase):
    @patch("Listings.dec_views.get_owned_admin_assets", return_value=["TOME0808!"])
    def test_admin_page_shows_the_shared_channel_and_no_way_to_open_a_table(self, _mock_admin_assets):
        user = get_user_model().objects.create_user(
            username="dec-admin",
            password="test-password",
            is_staff=True,
        )
        MessageChannelPolicy.objects.create(
            channel_key="tome0808_swapflow",
            channel_name="TOME0808~DECPOKER",
            network_mode="testnet",
            version=5,
            status="active",
            owner_account=user,
            manager_account=user,
            allowed_stages=list(DEFAULT_ALLOWED_STAGES),
            chain_metadata_status=MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED,
        )
        self.client.force_login(user)
        confirm_password_recently(self.client)

        response = self.client.get(reverse("dec_poker_admin"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'select name="channel_admin_asset"')
        self.assertNotContains(response, "create_instance")
        self.assertNotContains(response, "resume_instance")
        self.assertContains(response, "TOME0808~DECPOKER")


class DecPokerChannelPolicyTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="dec-channel-policy-admin",
            password="test-password",
            is_staff=True,
        )

    @patch("Listings.dec_service.validate_channel_console_asset", side_effect=ValueError("asset not yet confirmed"))
    @patch(
        "Listings.dec_service.create_channel_console_asset_for_user",
        return_value={
            "channel_asset_name": "TOME0808~SWAPFLOWV5",
            "txid": "v5-issuance-txid",
            "issuance_pending": True,
            "existing_issuance": True,
        },
    )
    def test_pending_unified_v5_channel_does_not_fall_back_to_active_v4(
        self,
        _mock_channel_creation,
        _mock_validation,
    ):
        v4 = MessageChannelPolicy.objects.create(
            channel_key=UNIFIED_WORKFLOW_CHANNEL_KEY,
            channel_name="TOME0808~SWAPFLOWV4",
            network_mode="testnet",
            version=4,
            status="active",
            owner_account=self.user,
            manager_account=self.user,
            allowed_stages=list(DEFAULT_ALLOWED_STAGES),
            chain_metadata_status=MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED,
        )
        v5 = MessageChannelPolicy.objects.create(
            channel_key=UNIFIED_WORKFLOW_CHANNEL_KEY,
            channel_name="TOME0808~SWAPFLOWV5",
            network_mode="testnet",
            version=UNIFIED_WORKFLOW_POLICY_VERSION,
            status="draft",
            owner_account=self.user,
            manager_account=self.user,
            allowed_stages=list(DEFAULT_ALLOWED_STAGES),
            issuance_txid="v5-issuance-txid",
            chain_metadata_status=MessageChannelPolicy.CHAIN_METADATA_STATUS_PENDING,
        )

        result = ensure_shared_dec_channel(self.user, {
            "network_mode": "testnet",
            "channel_admin_asset": "TOME0808!",
            "channel_tag": UNIFIED_WORKFLOW_CHANNEL_TAG,
        })

        v4.refresh_from_db()
        v5.refresh_from_db()
        self.assertFalse(result["created"])
        self.assertEqual(result["policy"].pk, v5.pk)
        self.assertEqual(result["channel_name"], "TOME0808~SWAPFLOWV5")
        self.assertEqual(
            result["chain_metadata_status"],
            MessageChannelPolicy.CHAIN_METADATA_STATUS_PENDING,
        )
        self.assertEqual(v4.status, "active")
        self.assertEqual(v5.status, "draft")


class DecPokerDisplayTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="visible-player",
            password="test-password",
        )
        wallet = UserWallet.objects.create(
            user=self.user,
            entropy="00",
            passphrase="",
        )
        address = WalletAddress.objects.create(
            wallet=wallet,
            network_mode="testnet",
            address="mhQ1mhr8qfehuNn6oCdXUyH9LkddAnnch2",
            wif="test-wif",
            account=0,
            index=0,
            is_change=False,
        )
        vault_profile = WalletProfile.objects.create(
            wallet=wallet,
            address=address,
            network_mode="testnet",
            name="Visible DEC Vault",
            is_main=True,
        )
        self.instance = DecPokerGameInstance.objects.create(
            creator=self.user,
            manager_account=self.user,
            network_mode="testnet",
            title="Visible Test Table",
            reward_asset_name="VISIBLEDEC",
            reward_asset_units=2,
            reward_supply=Decimal("1000"),
            entry_fee_evr=Decimal("0.5"),
            reward_per_win=Decimal("10"),
            system_fee_address=address.address,
            vault_profile=vault_profile,
            profile_tag_asset_name="VISIBLEDEC#ANT",
            profile_tag_txid="profile-tag-txid",
            active_server_seed_hash="a" * 64,
            active_server_seed_secret="server-seed",
            active_house_rule=DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE,
            status=DecPokerGameInstance.STATUS_ACTIVE,
            is_active=True,
        )
        self.hand = DecPokerHand.objects.create(
            game_instance=self.instance,
            player=self.user,
            wager_evr=Decimal("0.5"),
            reward_amount=Decimal("10"),
            reward_asset_name="VISIBLEDEC",
            result=DecPokerHand.RESULT_WIN,
            player_cards=[{"rank": "A", "suit": "S"}, {"rank": "K", "suit": "H"}],
            dealer_cards=[
                {"rank": "Q", "suit": "C"},
                {"rank": "J", "suit": "D"},
                {"rank": "10", "suit": "S"},
            ],
            outcome_detail={"house_rule": DEC_HOUSE_RULE_DEALER_BEST_TWO_OF_THREE},
            client_seed="client-seed",
            server_seed_hash="a" * 64,
            server_seed_revealed="server-seed",
            fairness_nonce=1,
            fairness_digest="b" * 64,
            spend_txid="c" * 64,
        )
        self.client.force_login(self.user)
        confirm_password_recently(self.client)

    def test_the_lobby_offers_no_dealer_table_but_links_to_past_hands(self):
        response = self.client.get(reverse("dec_poker_lobby"))
        self.assertNotContains(response, "Visible Test Table")
        self.assertContains(response, reverse("dec_poker_hands"))

        for whose in ("", "?whose=mine"):
            page = self.client.get(reverse("dec_poker_hands") + whose)
            self.assertContains(page, "visible-player")
            self.assertContains(page, reverse("dec_poker_hand_verify", args=[self.hand.pk]))
            self.assertContains(page, reverse("dec_poker_instance", args=[self.instance.pk]))

    def test_instance_page_keeps_the_odds_and_fairness_details(self):
        response = self.client.get(reverse("dec_poker_instance", args=[self.instance.id]))

        self.assertContains(response, 'class="mono-value"', count=2)
        self.assertContains(response, self.instance.vault_profile.address.address)
        self.assertContains(response, "Dealer selects the best two of three cards and wins ties.")
        self.assertContains(response, "4588643/10179260")

    def test_table_page_explains_the_players_last_hand(self):
        response = self.client.get(reverse("dec_poker_instance", args=[self.instance.id]))

        self.assertContains(response, "You won 10 VISIBLEDEC")
        self.assertContains(response, "Your ace and king beat queen and jack.")
        self.assertContains(response, 'aria-label="ten of spades, not used"')
        self.assertNotContains(response, "is-reveal")

    def test_table_page_does_not_show_an_unfinished_payment_as_a_win(self):
        DecPokerHand.objects.filter(pk=self.hand.pk).update(
            settlement_status=DecPokerHand.SETTLEMENT_STATUS_FAILED,
        )

        response = self.client.get(reverse("dec_poker_instance", args=[self.instance.id]))

        self.assertNotContains(response, "You won")
        self.assertContains(response, "Not completed")

    def test_every_table_is_closed_whatever_its_status_says(self):
        response = self.client.get(reverse("dec_poker_instance", args=[self.instance.id]))

        self.assertNotContains(response, 'id="deal-button"')
        self.assertContains(response, "This table is closed")

    def test_cards_match_their_place_in_the_card_sheet(self):
        # The sheet's rows are clubs, hearts, spades, diamonds.
        html = Template(
            "{% load poker_tags %}{% playing_card card %}"
        ).render(Context({"card": {"rank": "10", "suit": "D"}}))

        self.assertIn('aria-label="ten of diamonds"', html)
        self.assertIn("--column: 9; --row: 3;", html)

    def test_verify_page_shows_the_hand(self):
        response = self.client.get(reverse("dec_poker_hand_verify", args=[self.hand.id]))

        self.assertContains(response, "Something does not match.")
        self.assertContains(response, "ace and king")

    def test_hand_descriptions_cover_ties_and_pairs(self):
        self.hand.player_cards = [{"rank": "6", "suit": "S"}, {"rank": "6", "suit": "H"}]
        self.hand.dealer_cards = [
            {"rank": "6", "suit": "C"}, {"rank": "9", "suit": "C"}, {"rank": "6", "suit": "D"},
        ]
        self.hand.result = DecPokerHand.RESULT_LOSE

        shown = describe_dec_poker_hand(self.hand)

        self.assertEqual(shown["reason"], "You both have a pair of sixes. The dealer wins ties.")
        self.assertEqual([item["unused"] for item in shown["dealer"]["cards"]], [False, True, False])

    def _bind_hand_to_payout_policy(self, idempotency_key):
        policy = ensure_dec_poker_payout_policy(self.instance)
        self.hand.payout_policy = policy
        self.hand.payout_policy_version = policy.version
        self.hand.payout_policy_hash = policy.policy_hash
        self.hand.payout_policy_snapshot = _payout_policy_snapshot(policy)
        self.hand.idempotency_key = idempotency_key
        self.hand.save(update_fields=[
            "payout_policy",
            "payout_policy_version",
            "payout_policy_hash",
            "payout_policy_snapshot",
            "idempotency_key",
        ])
        return policy

    def test_payout_policy_publishes_exact_cross_asset_terms(self):
        policy = ensure_dec_poker_payout_policy(self.instance)

        self.assertEqual(policy.version, 1)
        self.assertEqual(policy.win_probability_numerator, 4588643)
        self.assertEqual(policy.win_probability_denominator, 10179260)
        self.assertEqual(policy.rtp_status, policy.RTP_STATUS_VALUATION_REQUIRED)
        self.assertIsNone(policy.rtp_percent)
        self.assertEqual(
            policy.payout_table["expected_return"]["amount_per_wager"],
            "6.45327912",
        )
        with self.assertRaises(ValidationError):
            policy.save()

    def test_ledger_hash_chain_is_tamper_evident_and_append_only(self):
        policy = self._bind_hand_to_payout_policy("audit-ledger-hand")
        accepted_entry = _append_dec_poker_ledger_entry(
            self.hand,
            policy,
            DecPokerPayoutLedgerEntry.EVENT_WAGER_ACCEPTED,
            currency="EVR",
            stake_amount=self.hand.wager_evr,
        )
        spend_entry = _append_dec_poker_ledger_entry(
            self.hand,
            policy,
            DecPokerPayoutLedgerEntry.EVENT_WAGER_SPEND_SETTLED,
            currency="EVR",
            stake_amount=self.hand.wager_evr,
            balance_delta=-self.hand.wager_evr,
            external_txid=self.hand.spend_txid,
        )

        verification = verify_dec_poker_payout_ledger(self.hand)
        self.assertTrue(verification["is_valid"])
        self.assertEqual(accepted_entry.sequence, 1)
        self.assertEqual(spend_entry.previous_entry_hash, accepted_entry.entry_hash)
        with self.assertRaises(ValidationError):
            accepted_entry.save()

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                DecPokerPayoutLedgerEntry.objects.filter(pk=spend_entry.pk).update(entry_hash="0" * 64)
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                DecPokerPayoutLedgerEntry.objects.filter(pk=spend_entry.pk).delete()
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                DecPokerPayoutPolicy.objects.filter(pk=policy.pk).update(
                    rtp_disclosure="tampered",
                )
        self.assertTrue(verify_dec_poker_payout_ledger(self.hand)["is_valid"])

    def test_verify_endpoint_returns_ledger_integrity(self):
        policy = self._bind_hand_to_payout_policy("verify-ledger-hand")
        _append_dec_poker_ledger_entry(
            self.hand,
            policy,
            DecPokerPayoutLedgerEntry.EVENT_WAGER_ACCEPTED,
            currency="EVR",
            stake_amount=self.hand.wager_evr,
        )

        response = self.client.get(
            f"{reverse('dec_poker_hand_verify', args=[self.hand.id])}?format=json"
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ledger_verification"]["is_valid"])


class DecPokerFairnessTests(TestCase):
    def test_deterministic_shuffle_is_repeatable(self):
        first = _deterministic_shuffled_deck("server-seed", "client-seed", 7)
        second = _deterministic_shuffled_deck("server-seed", "client-seed", 7)
        self.assertEqual(first, second)

    def test_different_nonce_changes_shuffle(self):
        first = _deterministic_shuffled_deck("server-seed", "client-seed", 7)
        second = _deterministic_shuffled_deck("server-seed", "client-seed", 8)
        self.assertNotEqual(first, second)

    def test_house_wins_ties(self):
        for nonce in range(1, 500):
            result = _draw_simple_poker_hand("seed", "seed", nonce)
            if result["player_score"] == result["dealer_score"]:
                self.assertEqual(result["result"], DecPokerHand.RESULT_LOSE)
                return
        self.fail("Expected to find at least one deterministic tie scenario for fairness validation.")

    def test_dealer_best_two_of_three_is_house_favored(self):
        player_wins = 0
        trial_count = 1000
        for nonce in range(1, trial_count + 1):
            hand = _draw_simple_poker_hand(f"server-{nonce}", "client-seed", nonce)
            player_wins += int(hand["result"] == DecPokerHand.RESULT_WIN)
            self.assertEqual(len(hand["dealer_cards"]), 3)

        self.assertLess(player_wins / trial_count, 0.4)

    def test_legacy_house_rule_remains_verifiable(self):
        server_seed = "legacy-server-seed"
        hand_data = _draw_simple_poker_hand(
            server_seed,
            "legacy-client-seed",
            1,
            house_rule=DEC_HOUSE_RULE_LEGACY,
        )
        hand = SimpleNamespace(
            server_seed_revealed=server_seed,
            server_seed_hash=hashlib.sha256(server_seed.encode("utf-8")).hexdigest(),
            client_seed="legacy-client-seed",
            fairness_nonce=1,
            player_cards=hand_data["player_cards"],
            dealer_cards=hand_data["dealer_cards"],
            result=hand_data["result"],
            fairness_digest=hand_data["fairness_digest"],
            outcome_detail={"house_rule": DEC_HOUSE_RULE_LEGACY},
        )

        verification = verify_dec_poker_hand(hand)

        self.assertTrue(verification["is_valid"])
        self.assertEqual(verification["house_rule"], DEC_HOUSE_RULE_LEGACY)


class DecPokerSettlementTests(TestCase):
    def test_games_run_on_either_evrmore_network(self):
        self.assertEqual(_normalize_network_mode("testnet"), "testnet")
        self.assertEqual(_normalize_network_mode("mainnet"), "mainnet")
        with self.assertRaisesRegex(ValueError, "Unknown Evrmore network"):
            _normalize_network_mode("regtest")

    @patch("Listings.dec_service.sign_and_broadcast_raw_transaction", return_value="message-txid")
    @patch(
        "Listings.dec_service.create_raw_asset_transfer_transaction",
        return_value={"raw_tx": "raw-message", "inputs": [], "outputs": []},
    )
    @patch("Listings.dec_service._upload_json", return_value=SimpleNamespace(cid="QmDecEvent"))
    @patch("Listings.dec_service._channel_signer", return_value=("signer-address", "signer-wif"))
    @patch("Listings.dec_service._active_dec_policy", return_value=SimpleNamespace(id=7, channel_name="ROOT~DEC"))
    def test_stage_event_uses_raw_asset_transfer(
        self,
        mock_policy,
        mock_channel_signer,
        mock_upload,
        mock_raw_transfer,
        mock_sign_and_broadcast,
    ):
        instance = SimpleNamespace(id=3, network_mode="testnet", reward_asset_name="DECWIN")

        result = broadcast_dec_stage(instance, "game_spend_recorded", None, {
            "wager_evr": "1",
            "settlement_id": str(uuid.uuid4()),
        })

        self.assertEqual(result["status"], "broadcasted")
        self.assertEqual(result["txid"], "message-txid")
        mock_raw_transfer.assert_called_once_with(
            from_address="signer-address",
            to_address="signer-address",
            asset_name="ROOT~DEC",
            asset_quantity=Decimal("1"),
            message="QmDecEvent",
            expire_time=0,
            chain_unconfirmed=True,
            fee_address="signer-address",
        )
        mock_sign_and_broadcast.assert_called_once_with("raw-message", wif_keys=["signer-wif"])

        # A player's hand is recorded at the player's cost.
        with (
            patch("Listings.dec_service._primary_address_and_wif", return_value=("player-address", "player-wif")),
            patch("Listings.dec_service.public_address", return_value="player-address"),
        ):
            broadcast_dec_stage(instance, "game_spend_recorded", SimpleNamespace(username="a-username"), {
                "wager_evr": "1",
                "settlement_id": str(uuid.uuid4()),
            })
        self.assertEqual(mock_raw_transfer.call_args.kwargs["from_address"], "signer-address")
        self.assertEqual(mock_raw_transfer.call_args.kwargs["fee_address"], "player-address")
        mock_sign_and_broadcast.assert_called_with("raw-message", wif_keys=["signer-wif", "player-wif"])
        payload = mock_upload.call_args.args[0]
        self.assertEqual(payload["details"]["actor"], "player-address")
        self.assertNotIn("a-username", str(payload))

    @patch("Listings.dec_service.sign_and_broadcast_raw_transaction", side_effect=Exception("txn-mempool-conflict"))
    @patch(
        "Listings.dec_service.create_raw_asset_transfer_transaction",
        return_value={"raw_tx": "raw-message", "inputs": [], "outputs": []},
    )
    @patch("Listings.dec_service._upload_json", return_value=SimpleNamespace(cid="QmDecEvent"))
    @patch("Listings.dec_service._channel_signer", return_value=("signer-address", "signer-wif"))
    @patch("Listings.dec_service._active_dec_policy", return_value=SimpleNamespace(id=7, channel_name="ROOT~DEC"))
    def test_stage_event_records_mempool_conflict_without_raising(
        self,
        _mock_policy,
        _mock_channel_signer,
        _mock_upload,
        _mock_raw_transfer,
        _mock_sign_and_broadcast,
    ):
        instance = SimpleNamespace(id=3, network_mode="testnet", reward_asset_name="DECWIN")

        result = broadcast_dec_stage(instance, "game_spend_recorded", None, {
            "wager_evr": "1",
            "settlement_id": str(uuid.uuid4()),
        })

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["txid"], "")
        self.assertIn("txn-mempool-conflict", result["reason"])

    @patch("Listings.dec_service._upload_json", side_effect=Exception("IPFS upload unavailable"))
    @patch("Listings.dec_service._active_dec_policy", return_value=SimpleNamespace(id=7, channel_name="ROOT~DEC"))
    def test_stage_event_records_upload_failure_without_raising(self, _mock_policy, _mock_upload):
        instance = SimpleNamespace(id=3, network_mode="testnet", reward_asset_name="DECWIN")

        result = broadcast_dec_stage(instance, "game_spend_recorded", None, {
            "wager_evr": "1",
            "settlement_id": str(uuid.uuid4()),
        })

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["txid"], "")
        self.assertEqual(result["payload_cid"], "")
        self.assertIn("IPFS upload unavailable", result["reason"])
