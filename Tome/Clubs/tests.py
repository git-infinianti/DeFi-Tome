from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from DeFi import calls
from Practice import elsewhere
from Practice.chain import AtomicTransaction, Party, PracticeError
from Practice.models import SharedItem
from User.testing import confirm_password_recently
from Wallet import asset_terms, holder_rules
from Wallet.models import UserWallet, WalletAddress
from Wallet.rpc import freeze_all_script, holder_rule_script, tag_script, toll_for

from . import services, sharing
from .models import Club, JoinRequest

OWNER, MEMBER, OTHER = (f'm{letter}' + 'x' * 32 for letter in 'abc')
P2PKH, P2SH = 'mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn', '2MzQwSSnBHWHqSAqtTVQ6v47XtaisrJa1Vc'
SITE = 'ab' * 32


class RuleTests(SimpleTestCase):
    def test_makes_and_reads_rules(self):
        self.assertEqual(holder_rules.make_rule(['#FANS', '#CREW'], True), 'FANS&CREW')
        self.assertEqual(holder_rules.make_rule(['#FANS', '#CREW', '#FANS'], False), 'FANS|CREW')
        self.assertEqual(holder_rules.make_rule([], True), 'true')
        self.assertEqual(holder_rules.rule_badges('FANS&CREW'), ['#FANS', '#CREW'])

    def test_badges_under_a_badge_cannot_be_in_a_rule(self):
        with self.assertRaisesMessage(ValueError, 'whole badges'):
            holder_rules.make_rule(['#FANS/#GOLD'], True)
        with self.assertRaisesMessage(ValueError, 'too many'):
            holder_rules.make_rule([f'#BADGE{number:020}' for number in range(4)], True)

    def test_who_passes(self):
        for rule, tags, passes in (
            ('true', (), True), ('FANS', (), False), ('FANS', ('#FANS',), True), ('FANS', ('#FANS/#GOLD',), True),
            ('FANS&CREW', ('#FANS',), False), ('FANS&CREW', ('#FANS', '#CREW'), True), ('FANS|CREW', ('#CREW',), True),
            ('FANS&!CREW', ('#FANS',), None), ('#FANS | #CREW', ('#CREW',), True),
        ):
            self.assertIs(holder_rules.rule_allows(rule, tags), passes, rule)

    def test_an_unreachable_node_does_not_stop_anything(self):
        with patch.object(holder_rules, 'RPC') as node:
            node.checkglobalrestriction.side_effect = Exception('offline')
            holder_rules.check_transfer('$FANS', OWNER, MEMBER)
            node.checkglobalrestriction.side_effect = None
            node.checkglobalrestriction.return_value = True
            holder_rules.check_transfer('FANS', OWNER, MEMBER)
            with self.assertRaisesMessage(holder_rules.HolderRefused, 'paused'):
                holder_rules.check_transfer('$FANS', OWNER, MEMBER)


class TermsTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.node = self.enterContext(patch.object(asset_terms, 'RPC'))
        self.tolls = self.enterContext(patch.object(asset_terms, 'tolls_work', return_value=True))
        self.node.getassetdata.side_effect = lambda name: {'toll_amount': 0.5 if name == 'ART' else 0}
        self.node.getverifierstring.return_value = 'FANS'

    def test_what_people_are_told(self):
        page = Template('{% asset_terms "ART" "EVR" "GOLD" "$FANCLUB" "ART" %}').render(Context())
        self.assertEqual(page.count('<p'), 2)
        self.assertIn('The creator of ART gets 0.5 EVR for each one that is sent', page)
        self.assertIn('can only be held by people with the badge #FANS', page)

    def test_the_node_is_asked_once(self):
        for _turn in range(3):
            asset_terms.terms_of('ART')
            asset_terms.terms_of('GOLD')
        self.assertEqual(self.node.getassetdata.call_count, 2)
        self.node.getassetdata.side_effect = Exception('offline')
        self.assertEqual([asset_terms.terms_of(name) for name in ('COPPER', 'IRON', 'ART')][:2], ['', ''])
        self.assertEqual(self.node.getassetdata.call_count, 3)

    def test_without_tolls_nothing_is_asked(self):
        self.tolls.return_value = False
        self.assertEqual(asset_terms.terms_of('ART'), '')
        self.node.getassetdata.assert_not_called()


class OrderTests(SimpleTestCase):
    def test_an_order_for_a_coin_that_can_never_arrive_is_refused(self):
        from Listings.views import _check_can_receive
        pair = SimpleNamespace(base_token='$FANS', quote_token='EVR')
        with patch('Listings.views._get_user_primary_address', return_value=MEMBER), patch.object(holder_rules, 'RPC') as node:
            node.checkglobalrestriction.return_value = False
            node.checkaddressrestriction.return_value = False
            node.getverifierstring.return_value = 'FANS'
            node.listtagsforaddress.return_value = []
            with self.assertRaisesMessage(ValueError, 'can only be held by people with the badge #FANS'):
                _check_can_receive(None, pair, 'buy')
            _check_can_receive(None, pair, 'sell')
            node.listtagsforaddress.return_value = ['#FANS']
            _check_can_receive(None, pair, 'buy')


class ScriptTests(SimpleTestCase):
    """The outputs as Evrmore's own source describes them (src/assets/assettypes.h)."""

    def test_scripts(self):
        self.assertRegex(tag_script(P2PKH, '#FANS', True).hex(), '^c014[0-9a-f]{40}0705' + b'#FANS'.hex() + '01$')
        self.assertTrue(tag_script(P2PKH, '#FANS', False).hex().endswith('00'))
        self.assertEqual(freeze_all_script('$FANS', True).hex(), 'c050500705' + b'$FANS'.hex() + '01')
        self.assertEqual(holder_rule_script('#FANS & #CREW').hex(), 'c0500a09' + b'FANS&CREW'.hex())

    def test_only_ordinary_addresses_can_have_a_badge(self):
        with self.assertRaisesMessage(ValueError, 'several keys'):
            tag_script(P2SH, '#FANS', True)

    def test_toll(self):
        self.assertEqual(toll_for(4 * 10 ** 8, 5 * 10 ** 7), 2 * 10 ** 8)
        self.assertEqual(toll_for(1, 1), 5_000)


class TransactionTests(SimpleTestCase):
    def test_refuses_two_things_at_once(self):
        party = Party(keys={OWNER: 'key'}, change=OWNER)
        build = AtomicTransaction(party)
        build.freeze(party, '$FANS')
        for more in (
            lambda: build.freeze(party, '$FANS'), lambda: build.tag(party, '#FANS', [P2PKH]),
            lambda: build.issue_asset('qualifier', '#MORE', OWNER),
        ):
            with self.assertRaises(ValueError):
                more()

    def test_a_members_only_coin_never_loses_its_rule_by_accident(self):
        party = Party(keys={OWNER: 'key'}, change=OWNER)
        with self.assertRaisesMessage(ValueError, 'needs its rule'):
            AtomicTransaction(party).reissue_asset('$FANS', OWNER, 5, owner=party)


class ClubTestCase(TestCase):
    """The network is replaced by a dictionary of badges."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.people = {}
        for name, address in (('owner', OWNER), ('member', MEMBER)):
            user = User.objects.create_user(name, password='safe-password-123')
            wallet = UserWallet.objects.create(user=user, name='w', entropy='e', passphrase='')
            record = WalletAddress.objects.create(
                wallet=wallet, network_mode='testnet', account=0, index=0, address=address, wif=f'wif-{name}',
            )
            self.people[name] = SimpleNamespace(user=user, record=record)
        self.owner, self.member = self.people['owner'].user, self.people['member'].user
        self.club = Club.objects.create(
            network_mode='testnet', badge='#FANS', owner=self.owner, vault=self.people['owner'].record, title='The fans',
            joining=Club.OPEN, price=Decimal('5'),
        )
        self.tags = {}
        self.held = {OWNER: {'#FANS': 10 ** 8, 'FANS!': 10 ** 8, 'EVR': 10 ** 12}, MEMBER: {'EVR': 10 ** 10}}
        self.answers = {
            'listtagsforaddress': lambda address: sorted(self.tags.get(address, ())),
            'listaddressesfortag': lambda badge: [address for address, names in self.tags.items() if badge in names],
            'listassets': lambda pattern: ['$FANS'] if pattern == '$*' else [],
            'getaddressbalance': lambda request, _all: [
                {'assetName': name, 'balance': sats} for address in request['addresses'] for name, sats in self.held[address].items()
            ],
            'validateaddress': lambda address: {'isvalid': address in (OWNER, MEMBER, OTHER)},
            'getassetdata': lambda name: {'name': name, 'units': 0, 'amount': 10, 'reissuable': 1},
            'getverifierstring': lambda _coin: 'FANS', 'checkglobalrestriction': lambda _coin: False,
            'checkaddressrestriction': lambda _address, _coin: False, 'listaddressesbyasset': lambda _coin: {OWNER: 10},
        }
        for place in ('Clubs.services.call', 'Practice.chain.call'):
            self.enterContext(patch(place, side_effect=lambda method, *args: self.answers[method](*args)))
        self.enterContext(patch.object(services, 'RPC')).getverifierstring.return_value = 'FANS'
        self.enterContext(patch.object(services, 'user_party', side_effect=self.party))
        self.enterContext(patch.object(services, 'badge_addresses', side_effect=lambda user: [self.address(user)]))
        self.enterContext(patch('Clubs.services.spendable_outputs', return_value=[SimpleNamespace(address=OWNER)]))
        self.enterContext(patch('Practice.page.refresh_actions'))
        self.sent = []

        def perform(user, kind, summary, build, *, details=None, record=None):
            self.sent.append((user, kind, build))
            return SimpleNamespace(status='sent', summary=summary, txid='ab' * 32)
        self.enterContext(patch.object(services, 'perform', side_effect=perform))

    def address(self, user):
        return next(one.record.address for one in self.people.values() if one.user == user)

    def party(self, user):
        address = self.address(user)
        return Party(keys={address: 'wif'}, change=address)

    def client_of(self, user):
        self.client.force_login(user)
        confirm_password_recently(self.client)
        return self.client

    def post(self, user, name, data, *args):
        return self.client_of(user).post(reverse(name, args=args), data, follow=True).content.decode()

    def tag_patch(self):
        """Addresses in these tests are not real, so the scripts can't be made."""
        return patch('Practice.chain.tag_script', side_effect=lambda address, name, on: f'{address}{name}{on}'.encode())


class ClubTests(ClubTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(self.tag_patch())

    def test_joining_pays_the_owner_and_gives_the_badge(self):
        self.assertIn('You are joining', self.post(self.member, 'club', {'do': 'join', 'price': '5'}, self.club.pk))
        (user, kind, build), = self.sent
        self.assertEqual((user, kind, build.payer.change), (self.member, 'club_join', MEMBER))
        self.assertEqual(
            [(sender.change, to, coin, sats) for sender, to, coin, sats, *_rest in build.moves],
            [(MEMBER, OWNER, 'EVR', 5 * 10 ** 8), (OWNER, OWNER, '#FANS', 10 ** 8)],
        )
        self.assertEqual([meaning['address'] for _script, meaning in build.marks], [MEMBER])

    def test_a_changed_price_is_not_paid(self):
        self.assertIn('price has changed', self.post(self.member, 'club', {'do': 'join', 'price': '4'}, self.club.pk))
        self.assertEqual(self.sent, [])

    def test_a_club_that_asks_first(self):
        Club.objects.update(joining=Club.ASK)
        self.assertIn('does not let people join', self.post(self.member, 'club', {'do': 'join', 'price': '5'}, self.club.pk))
        self.post(self.member, 'club', {'do': 'ask', 'note': 'Hi <b>there'}, self.club.pk)
        self.assertIn('asked already', self.post(self.member, 'club', {'do': 'ask'}, self.club.pk))
        page = self.client_of(self.owner).get(reverse('club_manage', args=[self.club.pk])).content.decode()
        self.assertIn('Hi &lt;b&gt;there', page)
        self.assertNotIn('member</', page)  # never the username
        asked = JoinRequest.objects.get()
        self.post(self.owner, 'club_manage', {'do': 'decline', 'request': asked.pk}, self.club.pk)
        self.assertIn('ask again tomorrow', self.post(self.member, 'club', {'do': 'ask'}, self.club.pk))
        self.assertEqual(self.sent, [])

    def test_only_the_owner_manages(self):
        self.assertEqual(self.client_of(self.member).get(reverse('club_manage', args=[self.club.pk])).status_code, 404)
        self.client.logout()
        response = self.client.post(reverse('club', args=[self.club.pk]), {'do': 'join', 'price': '5'})
        self.assertRedirects(response, reverse('login'), fetch_redirect_response=False)
        self.assertEqual(self.sent, [])

    def test_badges_of_another_club_are_refused(self):
        page = self.post(self.owner, 'club_manage', {'do': 'give', 'badge': '#OTHER', 'address': OTHER}, self.club.pk)
        self.assertIn('does not belong to this club', page)

    def test_someone_with_a_badge_under_it_is_a_member(self):
        self.answers['listassets'] = lambda pattern: ['#FANS/#GOLD'] if pattern == '#FANS/*' else []
        self.tags = {MEMBER: {'#FANS/#GOLD'}}
        self.assertEqual(services.members('#FANS'), {MEMBER: ['#FANS/#GOLD']})

    def test_a_new_rule_must_fit_its_creator(self):
        with self.assertRaisesMessage(PracticeError, 'Your own address'):
            services.change_rule(self.owner, '$FANS', ['#CREW'], True)
        with self.assertRaisesMessage(PracticeError, 'rule already'):
            services.change_rule(self.owner, '$FANS', ['#FANS'], True)
        self.tags = {OWNER: {'#CREW'}}
        services.change_rule(self.owner, '$FANS', ['#CREW'], True)
        self.assertEqual(self.sent[0][2].issue['rule'], 'CREW')

    def test_only_the_creator_freezes(self):
        self.assertIn('Only whoever controls', self.post(self.member, 'member_coin', {'do': 'pause'}, '$FANS'))
        self.assertEqual(self.sent, [])
        self.assertIn('Paused', self.post(self.owner, 'member_coin', {'do': 'pause'}, '$FANS'))

    def test_pages(self):
        for name, args in (('clubs', ()), ('member_coins', ()), ('club', [self.club.pk]), ('member_coin', ['$FANS'])):
            self.client.logout()
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200, name)
            for user in (self.owner, self.member):
                self.assertEqual(self.client_of(user).get(reverse(name, args=args)).status_code, 200, name)
        self.assertEqual(self.client_of(self.owner).get(reverse('club_new')).status_code, 200)

    def test_an_unreachable_node(self):
        from Practice.chain import NodeUnavailable
        for method in self.answers:
            self.answers[method] = lambda *_args: (_ for _ in ()).throw(NodeUnavailable('No answer.'))
        for name, args in (
            ('clubs', ()), ('member_coins', ()), ('club', [self.club.pk]), ('club_new', ()), ('member_coin', ['$FANS']),
        ):
            self.assertContains(self.client_of(self.member).get(reverse(name, args=args)), 'No answer.')


class SharingTests(ClubTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(self.tag_patch())

    def item(self, **changes):
        data = {
            'kind': 'club', 'key': '7', 'vault': OTHER, 'proof': 'x', 'badge': '#AWAY', 'title': 'Far away', 'about': '',
            'joining': 'open', 'price': '2', **changes,
        }
        return SharedItem.objects.create(
            site=SITE, network_mode='testnet', kind='club', key='7', note=0, data=data, seen_at=timezone.now(),
        )

    def test_a_note_is_checked(self):
        data = self.item().data
        self.assertEqual(elsewhere._read_item(data), data)
        for wrong in ({'badge': 'AWAY'}, {'badge': '#AWAY/#GOLD'}, {'title': ''}, {'title': 'x' * 61}, {'joining': 'now'}, {'price': '-1'}, {'about': 'a\x00'}):
            self.assertIsNone(elsewhere._read_item({**data, **wrong}), wrong)

    def test_the_badge_must_be_at_the_address(self):
        held = {'#AWAY': 1}
        answers = {'getassetdata': lambda name: {'name': name}, 'listassetbalancesbyaddress': lambda _address: held}
        with patch.object(elsewhere, 'RPC') as node, patch.object(elsewhere.shared_swaps, '_ask', side_effect=lambda method, *args: answers[method](*args)):
            node.verifymessage.return_value = True
            data = self.item().data
            self.assertTrue(elsewhere._is_true(data, SITE, 'testnet'))
            cache.clear()
            held.clear()
            self.assertFalse(elsewhere._is_true(data, SITE, 'testnet'))

    def test_a_club_elsewhere_is_shown_and_joined_there(self):
        with self.settings(EVRLIGHT_RELAYS=['https://relay.invalid/']):
            item = self.item()
            self.assertContains(self.client_of(self.member).get(reverse('clubs')), 'Far away')
            with patch.object(elsewhere, 'ask', return_value=SimpleNamespace(status='sent', summary='x')) as ask:
                self.post(self.member, 'club', {'do': 'join', 'price': '2'}, item.ref)
        (_user, _item, kind, with_), values = ask.call_args
        self.assertEqual((kind, with_['address0'], values['gives']), ('club_join', MEMBER, {'EVR': Decimal('2.1')}))
        self.assertEqual(values['details']['tag'], {'badge': '#AWAY', 'addresses': [MEMBER], 'remove': False})

    def test_nobody_elsewhere_can_take_a_badge_from_someone(self):
        """The address with the badge has to pay itself, which only its owner can sign."""
        self.tags = {MEMBER: {'#FANS'}}
        stranger = User.objects.create_user('stranger')
        elsewhere._doers['club_leave'][0](stranger, str(self.club.pk), {'price': '5', 'address0': MEMBER})
        self.assertEqual(self.sent[0][2].payer, Party(keys={MEMBER: None}, change=MEMBER))

    def test_asking_from_elsewhere(self):
        body = {'do': 'ask_to_join', 'club': str(self.club.pk), 'network': 'testnet', 'addresses': [OTHER], 'note': 'Hello'}
        with self.assertRaisesMessage(calls.Refused, 'does not take requests'):
            sharing.answer(SITE, body)
        Club.objects.update(joining=Club.ASK)
        self.assertEqual(sharing.answer(SITE, body), {})
        self.assertEqual(JoinRequest.objects.get().address, OTHER)
        for wrong in ({'network': 'mainnet'}, {'addresses': ['nonsense']}, {'addresses': []}, {'club': 'x1'}, {'note': 5}):
            with self.assertRaises(calls.Refused):
                sharing.answer(SITE, {**body, **wrong})
