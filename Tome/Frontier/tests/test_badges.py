"""Badges of guilds. The network is a dictionary of badges here. The real one is in scripts/chain_scenarios/frontier.py."""
from types import SimpleNamespace
from unittest.mock import patch

from django.urls import reverse

from Clubs.models import Club
from Frontier import badges, deeds
from Frontier.models import GuildBadge, GuildMember
from Frontier.testing import TownCase
from Chain.chain import NodeUnavailable, ChainError
from User.testing import confirm_password_recently
from Wallet.models import WalletAddress


class BadgeCase(TownCase):
    def setUp(self):
        super().setUp()
        self.tags, self.held, self.own = {}, {}, {}
        for target, stand_in in {
            'Frontier.badges.clubs.badge_addresses': lambda user: [f'at-{user.username}'],
            'Frontier.badges.clubs.members': lambda badge: {address: [badge] for address, names in self.tags.items() if badge in names},
            'Frontier.badges.clubs.without': lambda badge, addresses: [one for one in addresses if badge not in self.tags.get(one, ())],
            'Frontier.badges.clubs.purse': lambda user: self.held.get(user.username, {}),
            'Frontier.badges.clubs.coins_for': lambda badge: ['$OWLCOIN'],
            'Frontier.badges.clubs.own_coins': lambda user: self.own.get(user.username, []),
            'Frontier.badges.user_party': lambda user: user.username,
        }.items():
            self.enterContext(patch(target, stand_in))
        self.build = self.enterContext(patch('Frontier.badges.AtomicTransaction'))
        self.perform = self.enterContext(patch('Frontier.badges.perform', return_value=SimpleNamespace(status='sent', summary='Got it')))
        self.ann, self.bob, self.eve = (self.player(coin=150) for _one in range(3))
        self.guild = self.do(self.ann, 'guild_found', name='Moon Owls', crest=3)['result']['guild']
        self.do(self.ann, 'guild_open', open=True)
        self.do(self.bob, 'guild_join', guild=self.guild)

    def member(self, settler):
        return GuildMember.objects.select_related('guild__land', 'settler__user').get(settler=settler)

    def with_badge(self, badge='#OWLS', owner=None):
        owner = (owner or self.ann).user
        vault = WalletAddress.objects.filter(network_mode='testnet').first() or self.land.pot
        self.held[owner.username] = {badge: 1}
        return Club.objects.create(network_mode='testnet', badge=badge, owner=owner, vault=vault, title='Owls', joining=Club.CLOSED)

    def refuse_it(self, text, do, *args):
        with self.assertRaisesMessage(ChainError, text):
            do(*args)


class DoingTests(BadgeCase):
    def test_a_member_collects_it_and_pays(self):
        self.refuse_it('no badge yet', badges.collect, self.member(self.bob))
        club = self.with_badge()
        badges.choose(self.member(self.ann), '#OWLS')
        badges.collect(self.member(self.bob))
        bob, ann = self.bob.user.username, self.ann.user.username
        self.build.assert_called_once_with(bob)
        self.build.return_value.tag.assert_called_once_with(ann, club.badge, [f'at-{bob}'])
        self.assertEqual(self.perform.call_args[0][0], self.bob.user)
        self.tags[f'at-{bob}'] = {'#OWLS'}
        self.refuse_it('have the badge already', badges.collect, self.member(self.bob))

    def test_only_the_leader_chooses_and_only_their_own(self):
        self.with_badge()
        self.refuse_it('Only the leader', badges.choose, self.member(self.bob), '#OWLS')
        self.refuse_it('Only the leader', badges.make, self.member(self.bob), 'OWLS')
        self.refuse_it('not in your wallet', badges.choose, self.member(self.ann), '#OTHERS')
        self.held[self.ann.user.username]['#SUNS'] = 1
        Club.objects.create(network_mode='testnet', badge='#SUNS', owner=self.eve.user, vault=self.land.pot, title='Suns')
        self.refuse_it('Somebody else', badges.choose, self.member(self.ann), '#SUNS')
        self.assertFalse(GuildBadge.objects.exists())

    def test_a_new_leader_does_not_hand_out_the_badge_of_the_old_one(self):
        self.with_badge()
        badges.choose(self.member(self.ann), '#OWLS')
        self.do(self.ann, 'guild_promote', member=self.member(self.bob).pk)
        self.refuse_it('no badge yet', badges.collect, self.member(self.bob))
        self.with_badge('#NEWOWLS', self.bob)
        badges.choose(self.member(self.bob), '#NEWOWLS')
        self.assertEqual(GuildBadge.objects.get().club.badge, '#NEWOWLS')

    def test_taking_it_back(self):
        self.with_badge()
        badges.choose(self.member(self.ann), '#OWLS')
        bob = f'at-{self.bob.user.username}'
        self.tags[bob] = {'#OWLS'}
        with patch('Frontier.badges.clubs.take_back') as take:
            self.refuse_it('somebody in your guild', badges.take_back, self.member(self.ann), bob)
            self.refuse_it('has no badge', badges.take_back, self.member(self.ann), 'nobody')
            self.refuse_it('Only the leader', badges.take_back, self.member(self.bob), bob)
            self.do(self.bob, 'guild_leave')
            badges.take_back(self.member(self.ann), bob)
        take.assert_called_once_with(self.ann.user, '#OWLS', [bob])

    def test_the_guild_coin_is_frozen_only_where_somebody_left(self):
        self.with_badge()
        badges.choose(self.member(self.ann), '#OWLS')
        ann, bob = self.ann.user.username, f'at-{self.bob.user.username}'
        with patch('Frontier.badges.clubs.freeze') as freeze:
            self.refuse_it('not a coin of your guild', badges.freeze, self.member(self.ann), '$OWLCOIN', bob)
            self.own[ann] = ['$OWLCOIN']
            self.refuse_it('Only the leader', badges.freeze, self.member(self.bob), '$OWLCOIN', bob)
            self.refuse_it('belongs to somebody in your guild', badges.freeze, self.member(self.ann), '$OWLCOIN', bob)
            self.refuse_it('not a coin of your guild', badges.freeze, self.member(self.ann), '$OTHER', 'gone')
            badges.freeze(self.member(self.ann), '$OWLCOIN', 'gone')
            self.do(self.bob, 'guild_leave')
            badges.freeze(self.member(self.ann), '$OWLCOIN', bob)
            badges.freeze(self.member(self.ann), '$OWLCOIN', bob, end=True)
        self.assertEqual([call.args for call in freeze.call_args_list], [(self.ann.user, '$OWLCOIN', 'gone')] + [(self.ann.user, '$OWLCOIN', bob)] * 2)
        self.assertEqual([call.kwargs for call in freeze.call_args_list], [{'end': False}, {'end': False}, {'end': True}])

    def test_a_guest_gets_it_at_home(self):
        self.with_badge()
        badges.choose(self.member(self.ann), '#OWLS')
        guest = SimpleNamespace(address='home-of-bob', network_mode='testnet')
        with patch('Frontier.badges.guest_of', lambda user: guest if user == self.bob.user else None):
            badges.collect(self.member(self.bob))
        self.assertEqual(self.build.return_value.tag.call_args[0][2], ['home-of-bob'])

    def test_it_is_not_in_the_record(self):
        before = deeds.snapshot(self.land)
        self.with_badge()
        badges.choose(self.member(self.ann), '#OWLS')
        self.assertEqual(deeds.snapshot(self.land), before)


class PageTests(BadgeCase):
    def page(self, settler):
        self.client.force_login(settler.user)
        return self.client.get(reverse('frontier_guild', args=[self.land.pk]))

    def test_what_each_sees(self):
        self.assertContains(self.page(self.eve), 'not in a guild here')
        self.assertContains(self.page(self.bob), 'The leader of the guild can make one')
        self.assertNotContains(self.page(self.bob), 'value="make"')
        page = self.page(self.ann)
        self.assertContains(page, '<strong>1,000 ')
        self.assertContains(page, 'value="make"')
        self.with_badge()
        badges.choose(self.member(self.ann), '#OWLS')
        page = self.page(self.bob)
        for text in ('Get #OWLS', '0.1', 'OWLCOIN'):
            self.assertContains(page, text)
        self.assertNotContains(page, self.ann.user.username + '<')
        self.tags = {'at-' + self.bob.user.username: {'#OWLS'}, 'at-nobody': {'#OWLS'}}
        self.assertContains(self.page(self.bob), 'You have #OWLS')
        self.assertNotContains(self.page(self.bob), 'value="take"')
        self.assertContains(self.page(self.ann), 'value="take"', 1)

    def test_the_leader_sees_how_to_freeze_a_guild_coin(self):
        self.with_badge()
        badges.choose(self.member(self.ann), '#OWLS')
        self.assertNotContains(self.page(self.ann), 'value="freeze"')
        self.own[self.ann.user.username] = ['$OWLCOIN']
        self.assertContains(self.page(self.ann), 'value="freeze"')
        self.assertNotContains(self.page(self.bob), 'value="freeze"')
        self.assertContains(self.page(self.bob), 'restricted assets')

    def test_strangers_and_passwords(self):
        address = reverse('frontier_guild', args=[self.land.pk])
        self.assertEqual(self.client.get(address).status_code, 302)
        self.with_badge()
        badges.choose(self.member(self.ann), '#OWLS')
        self.client.force_login(self.bob.user)
        self.client.post(address, {'do': 'collect'})
        self.assertFalse(self.perform.called)
        self.client.force_login(self.eve.user)
        confirm_password_recently(self.client)
        self.assertEqual(self.client.post(address, {'do': 'collect'}).status_code, 404)
        self.assertFalse(self.perform.called)

    def test_without_a_node(self):
        with patch('Frontier.badges.clubs.purse', side_effect=NodeUnavailable('The node does not answer.')):
            self.assertContains(self.page(self.ann), 'The node does not answer.')
