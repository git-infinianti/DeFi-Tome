"""The money pages for players: the cashier, the counter, how chips work, the odds and proofs."""
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse

from Casino.limits import set_daily_cap, take_break
from Casino.models import PlayerSettings
from Practice.actions import fail_action
from Practice.chain import EVR, NodeUnavailable, PracticeError, to_sats
from Practice.models import ChainAction, TokenPool

from . import bank, cashier, counter, machines, play, refill
from .games import BY_SLUG, GAMES
from .models import House, Machine, Purse, Transfer
from .proof import coins
from .tests_bank import APPLES, CHIP, MachineCase

PASSWORD = 'a long password'


class PageCase(MachineCase):
    """Anna has 1000 chips, and the network fees are known."""

    def setUp(self):
        super().setUp()
        cache.clear()
        for user in (self.anna, self.ben):
            user.set_password(PASSWORD)
            user.save()
        self.ledger['anna', EVR] = to_sats(20)
        self.client.force_login(self.anna)

    def url(self, name, *more):
        return reverse(name, args=[self.house.pk, *more])

    def get(self, name='lucky_cashier', *more, status=200):
        response = self.client.get(self.url(name, *more))
        self.assertEqual(response.status_code, status)
        return response

    def post(self, name, *more, **data):
        return self.client.post(self.url(name, *more), {'confirm_password': PASSWORD, **data}, follow=True)

    def money(self):
        return self.seat(self.house).balance_sats


class CashierTests(PageCase):
    def test_what_is_here_and_what_it_takes(self):
        response = self.get()
        self.assertContains(response, 'value="1000"')
        self.assertContains(response, 'You have <strong>0</strong> Chip in your wallet', html=False)
        self.assertContains(response, '20% to the admin of this site')
        self.assertContains(response, 'The casino never buys chips back')
        self.assertContains(response, 'Nobody promises')
        self.assertContains(response, reverse('casino_stats'))
        self.assertNotContains(response, 'Swap for another coin')
        self.assertEqual(response.context['offer']['least'], 1)

    def test_only_for_somebody_signed_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url('lucky_cashier')).status_code, 302)
        for name in ('lucky_buy', 'lucky_bring', 'lucky_cash_out'):
            self.assertIn('login', self.client.post(self.url(name), {'amount': '1'}).headers['Location'])
            self.assertEqual(self.client.get(self.url(name)).status_code, 302)
        self.assertEqual(Transfer.objects.filter(kind='cash_out').count(), 0)

    def test_buying(self):
        prompt = self.client.post(self.url('lucky_buy'), {'amount': '100'})
        self.assertContains(prompt, '100 Chip for 1 test EVR, plus a small network fee. 0.2 goes to the admins of this site and 0.8 into the jackpot.')
        self.assertEqual(self.money(), to_sats(1000))
        response = self.post('lucky_buy', amount='100')
        self.assertContains(response, 'You bought 100 Chip for 1 test EVR.')
        self.assertContains(response, 'On the way')
        self.assertEqual(self.money(), to_sats(1000))
        # Looking at the page is enough to have it counted once it is in a block.
        ChainAction.objects.update(status='confirmed')
        self.assertNotContains(self.get(), 'On the way')
        self.assertEqual(self.money(), to_sats(1100))

    def test_every_admin_has_to_get_enough(self):
        type(self.ben).objects.filter(pk=self.ben.pk).update(is_staff=True)
        response = self.get()
        self.assertEqual((response.context['offer']['least'], response.context['offer']['sharing']), (1, 2))
        self.assertContains(response, '20% to the 2 admins of this site, in equal parts')
        self.assertContains(self.post('lucky_buy', amount='1'), 'You bought 1 Chip')
        with patch('Lucky.cashier.bank.split_sale', return_value={}):
            offer = self.get().context['offer']
        self.assertEqual((offer['sharing'], offer['jackpot_percent']), (0, 100))

    def test_the_least_that_is_shown_is_the_least_that_can_be_bought(self):
        for sharing in (1, 2, 3, 7):
            house = House(options={'chip_price': '0.0003', 'min_bet': '1'}, units=2)
            with patch('Lucky.bank.admins', return_value=range(sharing)), patch('Lucky.bank._address_of', str):
                least, found = cashier._least_chips(house)
                self.assertEqual(found, sharing)
                bank.split_sale(bank.evr_for(house, least))
                with self.assertRaises(PracticeError):
                    bank.split_sale(bank.evr_for(house, least - Decimal('0.01')))

    def test_nonsense_is_refused_in_words(self):
        for amount in ('', 'NaN', '-5', '0', '1.5', '1e400', 'abc'):
            for name in ('lucky_buy', 'lucky_bring'):
                response = self.post(name, amount=amount)
                self.assertRedirects(response, self.url('lucky_cashier'))
                self.assertEqual([message.level_tag for message in response.context['messages']], ['error'], (name, amount))
        self.assertEqual(Transfer.objects.count(), 1)

    def test_moving_out_and_bringing_back(self):
        prompt = self.client.post(self.url('lucky_cash_out'), {'amount': '400', 'coin': CHIP})
        self.assertContains(prompt, '400 Chip from Night Garden to your wallet')
        response = self.post('lucky_cash_out', amount='400', coin=CHIP)
        transfer = Transfer.objects.get(kind='cash_out')
        self.assertContains(response, reverse('lucky_proof', args=[transfer.pk]))
        self.assertContains(response, 'still on its way')
        self.assertContains(self.post('lucky_cash_out', amount='1', coin=CHIP), 'Your last payment is still on its way')
        self.confirm()
        self.assertEqual((self.money(), self.ledger['anna', CHIP]), (to_sats(600), to_sats(400)))
        self.assertContains(self.post('lucky_bring', amount='400'), 'on the way from your wallet')
        self.confirm()
        self.assertEqual(self.money(), to_sats(1000))
        self.check_books(self.house)

    def test_no_amount_is_everything(self):
        self.post('lucky_cash_out')
        self.assertEqual(self.money(), 0)

    def test_a_payment_that_never_happened(self):
        self.post('lucky_cash_out', amount='400')
        fail_action(Transfer.objects.get(kind='cash_out').action, 'no')
        self.assertContains(self.get(), 'It did not go through')

    def test_other_coins_and_a_jackpot(self):
        seat = self.seat(self.house)
        play.add_won(seat, 'counter', play.purse_of(seat, APPLES, APPLES, 2), to_sats('12.345'))
        play.purse_of(seat, EVR, EVR, 8)
        Purse.objects.filter(coin=EVR).update(balance_sats=to_sats(8))
        response = self.get()
        self.assertContains(response, 'won in a jackpot')
        self.assertContains(response, 'value="12.34"')
        self.assertContains(response, '0.005 stays here for now')
        self.assertContains(self.client.post(self.url('lucky_cash_out'), {'amount': '8', 'coin': EVR}), '8 test EVR from Night Garden')
        self.ledger['casino-pot1', APPLES] = to_sats('12.345')
        # No round won it, so a proof with it would not add up.
        Purse.objects.filter(coin=EVR).update(balance_sats=0)
        self.assertContains(self.post('lucky_cash_out', amount='12.34', coin=APPLES), '12.34 APPLES is on the way')

    def test_a_coin_that_was_never_won(self):
        self.assertContains(self.client.post(self.url('lucky_cash_out'), {'amount': '5', 'coin': '<b>'}), 'Confirm it')
        self.assertContains(self.post('lucky_cash_out', amount='5', coin=APPLES), 'nothing of that here')

    def test_dust_can_not_be_moved(self):
        seat = self.seat(self.house)
        seat.balance_sats = to_sats('0.5')
        [row] = cashier._holdings(self.house, seat)
        self.assertEqual((row['most'], row['stays']), (0, Decimal('0.5')))

    def test_an_open_round_comes_first(self):
        self.spin(self.house, 1, 'thorns', choice='3')
        self.assertContains(self.get(), 'Finish your open round first')

    def test_the_question_about_age_is_only_for_getting_in(self):
        PlayerSettings.objects.update(adult_since=None)
        self.get()
        for name in ('lucky_buy', 'lucky_bring'):
            response = self.client.post(self.url(name), {'amount': '5'}, headers={'referer': self.url('lucky_cashier')})
            self.assertTrue(response.headers['Location'].startswith(reverse('arcade_age')))
        self.post('lucky_cash_out', amount='400')
        self.assertEqual(self.money(), to_sats(600))

    def test_a_break_stops_only_what_goes_in(self):
        set_daily_cap(self.anna, Decimal(3))
        self.assertContains(self.get(), 'of your 3 test EVR a day right now')
        take_break(self.anna, 'day')
        self.assertContains(self.get(), 'taking a break until')
        self.assertContains(self.post('lucky_buy', amount='5'), 'taking a break from betting')
        self.post('lucky_cash_out', amount='400')
        self.assertEqual(self.money(), to_sats(600))

    def test_a_paused_casino_lets_everything_out(self):
        bank.set_paused(self.house, True)
        self.assertContains(self.get(), 'This casino is paused')
        self.post('lucky_cash_out', amount='400')
        self.assertEqual(self.money(), to_sats(600))

    def test_it_opens_when_the_node_is_off(self):
        with patch('Lucky.bank.spendable_outputs', side_effect=NodeUnavailable('The node is off.')):
            response = self.get()
        self.assertContains(response, 'The node is off.')
        self.assertContains(response, 'value="1000"')

    def test_no_evr_for_the_fee(self):
        self.ledger['anna', EVR] = 0
        self.assertContains(self.get(), 'Receive some first')

    def test_a_casino_without_sales(self):
        self.house = self.open_house(House.FROM_WALLET, 'River', coin=APPLES, deposit='500', chip_price='0')
        response = self.get()
        self.assertNotContains(response, 'Buy chips')
        self.assertContains(self.post('lucky_buy', amount='5'), 'sell chips')
        for page in ('lucky_coin', 'lucky_odds'):
            self.assertNotContains(self.get(page), 'The jackpot now')

    def test_where_to_swap(self):
        pool = TokenPool.objects.create(
            coin_a=CHIP, coin_b=EVR, share_asset='S', fee_percent=1, vault=self.house.pot, open_action=self.house.open_action, opened_by=self.staff,
        )
        self.assertContains(self.get(), f'?pool={pool.pk}')
        self.assertContains(self.get('lucky_coin'), f'?pool={pool.pk}')


class CounterTests(PageCase):
    def setUp(self):
        super().setUp()
        self.orchard = self.open()
        list(refill.run())
        self.orchard.refresh_from_db()

    def trade(self, what, **data):
        return self.client.post(self.url(f'lucky_counter_{what}', self.orchard.pk), data, follow=True)

    def test_prices_are_there_before_anybody_agrees(self):
        response = self.get()
        self.assertContains(response, 'for 2.1 Chip each. 300 for sale.')
        # Nobody bet on it yet, so it can't buy.
        self.assertNotContains(response, '<strong>Sell</strong>')
        counter.buy(self.house, self.anna, self.orchard, 100)
        response = self.get()
        self.assertContains(response, 'for 1.9 Chip each. The machine buys up to 110.52, and you have 100 here.')

    def test_trading_at_the_total_that_was_seen(self):
        self.assertContains(self.trade('buy', amount='100', total='210'), 'You bought 100 APPLES for 210 Chip.')
        self.assertContains(self.trade('sell', amount='50', total='95'), 'You sold 50 APPLES for 95 Chip.')
        self.assertEqual(self.money(), to_sats(1000 - 210 + 95))
        self.check_books(self.house)

    def test_another_total_is_asked_again(self):
        response = self.trade('buy', amount='100', total='200')
        self.assertContains(response, 'The price has changed')
        self.assertContains(response, '210 Chip')
        self.assertEqual((self.money(), Purse.objects.filter(balance_sats__gt=0).count()), (to_sats(1000), 0))
        response = self.trade('buy', amount='100')
        self.assertContains(response, 'Is this right?')
        self.trade('buy', amount='100', total=response.context['total'])
        self.assertEqual(self.money(), to_sats(790))
        self.assertContains(self.trade('sell', amount='50', total='96'), 'The price has changed')
        # Better than what was seen is fine.
        self.assertContains(self.trade('sell', amount='50', total='90'), 'You sold 50 APPLES for 95 Chip.')

    def test_what_is_refused(self):
        for amount in ('', '-1', 'NaN', 'Infinity', '0.001', '301', '1e99'):
            response = self.trade('buy', amount=amount, total='1')
            self.assertEqual([message.level_tag for message in response.context['messages']], ['error'], amount)
        self.assertContains(self.trade('sell', amount='1', total='0'), 'You have 0 APPLES here')
        self.assertEqual(self.money(), to_sats(1000))
        chips = self.machine(self.house)
        self.assertEqual(self.client.post(self.url('lucky_counter_buy', chips.pk), {'amount': '1'}).status_code, 404)

    def test_only_for_adults_who_are_not_on_a_break(self):
        take_break(self.anna, 'day')
        self.assertContains(self.trade('buy', amount='1', total='2.1'), 'taking a break')
        PlayerSettings.objects.update(adult_since=None)
        response = self.client.post(self.url('lucky_counter_buy', self.orchard.pk), {'amount': '1'})
        self.assertIn(reverse('arcade_age'), response.headers['Location'])
        self.assertEqual(self.money(), to_sats(1000))


class ReadingTests(PageCase):
    def test_how_chips_work_for_everyone(self):
        self.open()
        self.machine(self.house, amount='5000')
        self.client.logout()
        response = self.get('lucky_coin')
        self.house.refresh_from_db()
        self.assertEqual((response.context['bank'], response.context['players']), (coins(self.house.bank_sats), 1000))
        self.assertEqual(response.context['in_chip_pools'], 5000)
        for text in ('This is gambling', 'This is a test network', 'no more can ever be made', 'keeps the keys', '600 APPLES', self.house.till.address):
            self.assertContains(response, text)
        self.assertFalse(self.house.seats.filter(user=self.ben).exists())

    def test_a_shared_coin_and_real_money(self):
        garden = self.orchard()
        house = self.open_house(House.FROM_GARDEN, 'Shared', garden=garden, deposit='50')
        self.house = house
        self.assertContains(self.get('lucky_coin'), reverse('quibloom_coin', args=[garden.pk]))
        with patch('Lucky.floor._house', return_value=house), patch('Lucky.cashier._house', return_value=house):
            house.network_mode = 'mainnet'
            self.assertContains(self.get('lucky_coin'), 'is real money')

    def test_every_game_has_its_odds(self):
        for game in GAMES:
            if game.kind == 'slots':
                self.machine(self.house, game.slug)
        response = self.get('lucky_odds')
        for row in (*response.context['games'], *response.context['machines']):
            self.assertContains(response, f'id="{row["anchor"]}"')
            self.assertIn('you lose', row['back'])
            self.assertTrue(row['tables'], row['name'])
        self.assertEqual(len(response.context['games']) + len(response.context['machines']), len(GAMES))
        self.assertContains(response, 'one chance in 1,000,000')
        self.assertContains(response, 'a bet of 10 has 10 chances in 1,000,000')

    def test_a_machine_that_pays_another_coin(self):
        machine = self.open()
        machines.set_terms(machine, min_bet='2', max_bet='10', rate='0.25')
        response = self.get('lucky_odds')
        [row] = response.context['machines']
        self.assertEqual((row['highest'], row['biggest']), (8, 150))
        self.assertIn('about 23.76 APPLES come back', row['back'])
        self.assertContains(response, '1 to 10')
        self.assertContains(response, 'Settings it had before')
        # Three golden lights pay 1500 times the bet on one line, which is a fifth of the bet: 300 times 2 at a rate of 0.25.
        self.assertContains(response, 'What pays on one line, for a bet of 2 Chip')
        self.assertEqual(row['tables'][0]['rows'][0], ['Golden light', '150 APPLES'])

    def test_why_a_bet_can_not_be_higher(self):
        machine = self.open()
        self.assertIn('biggest win is 150 APPLES for each Chip', cashier._why_at(machine, Decimal(4)))
        self.assertIn('limit of this machine', cashier._why_at(machine, Decimal(10)))
        Machine.objects.update(status='paused')
        self.assertContains(self.get('lucky_odds'), 'It is paused, so it takes no bets.')
        Machine.objects.update(status='closed', ran_empty=True)
        self.assertContains(self.get('lucky_odds'), 'opens again once it is refilled')
        House.objects.update(bank_sats=to_sats(100))
        self.assertContains(self.get('lucky_odds'), 'too low for the smallest bet')


class ProofTests(PageCase):
    def proof(self, transfer, **data):
        return self.client.get(reverse('lucky_proof', args=[transfer.pk]), data)

    def test_anyone_can_check_a_payout(self):
        for _spin in range(5):
            self.spin(self.house, 2)
        self.open()
        for _spin in range(3):
            self.spin(self.house, 1, 'lucky-lanterns')
        transfer = bank.cash_out(self.house, self.anna, 5)
        self.client.logout()
        response = self.proof(transfer)
        self.assertContains(response, 'Everything adds up')
        self.assertContains(response, '8 rounds played again')
        self.assertNotContains(response, 'anna</')
        self.assertContains(response, 'Moon Wheel')
        self.assertContains(response, 'still on its way')
        self.assertContains(response, transfer.proof_cid)
        self.assertEqual(self.proof(transfer, file='').json(), transfer.proof)

    def test_it_is_checked_once(self):
        transfer = bank.cash_out(self.house, self.anna, 5)
        with patch('Lucky.cashier.check_proof', return_value=(True, [])) as check:
            self.proof(transfer)
            self.proof(transfer)
        self.assertEqual(check.call_count, 1)

    def test_a_wrong_proof(self):
        self.spin(self.house, 2)
        transfer = bank.cash_out(self.house, self.anna, 5)
        document = {**transfer.proof, 'amount': '5000'}
        Transfer.objects.filter(pk=transfer.pk).update(proof=document)
        self.assertContains(self.proof(transfer), 'Something is not right')
        cache.clear()
        Transfer.objects.filter(pk=transfer.pk).update(proof={'proof_of_play': 1})
        self.assertContains(self.proof(transfer), 'can be read')

    def test_a_payout_that_never_happened_and_other_payments(self):
        transfer = bank.cash_out(self.house, self.anna, 5)
        fail_action(transfer.action, 'no')
        self.assertContains(self.proof(transfer), 'nothing was paid')
        self.assertEqual(self.proof(Transfer.objects.get(kind='buy')).status_code, 404)

    def test_a_jackpot(self):
        with patch('Lucky.play.hits_jackpot', return_value=True), patch('Lucky.proof.hits_jackpot', return_value=True):
            self.spin(self.house, 1, 'lucky-lanterns')
            transfer = bank.cash_out(self.house, self.anna, coin=EVR)
            response = self.proof(transfer)
        self.assertContains(response, 'moved 8 test EVR')
        self.assertContains(response, 'Won the jackpot of 8 test EVR')


class WordsTests(SimpleTestCase):
    def test_what_comes_back(self):
        self.assertEqual(
            cashier.comes_back(BY_SLUG['scratch']), 'Out of every 100 chips bet, about 94.5 come back on average. So you lose in the long run.')
        self.assertIn('you lose about 0.57 on average with the best choices', cashier.comes_back(BY_SLUG['blackjack']))
        self.assertIn('about 97 come back', cashier.comes_back(BY_SLUG['thorns']))
        self.assertIn('98.94 on Bank, 98.76 on Player and 85.64 on Tie', cashier.comes_back(BY_SLUG['baccarat']))

    def test_prices_are_rounded_against_the_reader(self):
        self.assertEqual(cashier._easy(Decimal('3.33333'), 'ROUND_UP'), Decimal('3.3334'))
        self.assertEqual(cashier._easy(Decimal('0.000123456'), 'ROUND_DOWN'), Decimal('0.00012345'))
