import random
from unittest.mock import patch

from django.db import IntegrityError, transaction

from Frontier import guilds, market, play
from Frontier.clock import DAY, HOUR, WEEK
from Frontier.models import COIN, Banner, Council, Event, Front, Guild, GuildMember, GuildRequest, Line, Resident, War
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn

ROUND = 3 * DAY


class GuildCase(TownCase):
    def setUp(self):
        # Only guilds here, so that the coins of the other parts don't move in between.
        patcher = patch('Frontier.play.PARTS', ('guilds',))
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def do(self, settler, what, /, **data):
        """A guild has a name too."""
        return play.act(settler.land, settler.user, what, data)

    def guild(self, name='Moon Owls', leader=None, is_open=True, **purse):
        leader = leader or self.player(coin=1100)
        number = self.do(leader, 'guild_found', name=name, crest=3)['result']['guild']
        if is_open:
            self.do(leader, 'guild_open', open=True)
        return leader, Guild.objects.get(pk=number)

    def dues(self, region, amount):
        with take_turn(self.land) as turn:
            turn.move('chest', f'dues:{region}', COIN, int(amount * SATS))
            turn.note('fees')

    def guard(self, settler, power=10_000):
        one = self.quib(settler, power=power)
        Resident.objects.filter(pk=one.pk).update(job=Resident.GUARD)
        return one

    def refuse(self, settler, what, text='', /, **data):
        with self.assertRaises(TownError) as caught:
            self.do(settler, what, **data)
        self.assertIn(text, str(caught.exception))

    def region(self, key, settler=None):
        return next(one for one in self.see(settler)['guilds']['regions'] if one['key'] == key)


class GuildTests(GuildCase):
    def test_founding(self):
        ann, bob, poor = self.player(coin=150), self.player(coin=150), self.player(coin=99)
        chest = self.has('chest')
        self.refuse(poor, 'guild_found', 'You have only 99', name='Moon Owls', crest=0)
        self.do(ann, 'guild_found', name='  Moon   Owls ', crest=11)
        self.assertEqual((self.has(ann), self.has('chest')), (50 * SATS, chest + 100 * SATS))
        for name in ('moon owls', 'M00N OWLS', 'Moon 0wl5', 'MoonOwls', 'Moon OwIs'):
            self.refuse(bob, 'guild_found', 'looks the same', name=name, crest=1)
        for name in ('ab', 'x' * 25, 'Möon', 'a_b_c', '<b>x', '123', None, ['Moon'], 5, 'Owls\u200b', 'x' * 10_000):
            self.refuse(bob, 'guild_found', '3 to 24', name=name, crest=1)
        for crest in (-1, 12, '3', None, True, [1], 1.5, 10**40, float('inf'), float('nan')):
            self.refuse(bob, 'guild_found', 'crest', name='Sun Cats', crest=crest)
        self.refuse(ann, 'guild_found', 'You are in a guild', name='Sun Cats', crest=1)
        self.do(bob, 'guild_found', name='Sun Cats', crest=1.0)
        self.assertEqual(self.see(ann)['guilds']['mine']['name'], 'Moon Owls')

    def test_joining(self):
        ann, owls = self.guild(is_open=False)
        cat, suns = self.guild('Sun Cats', is_open=False)
        bob = self.player()
        self.assertEqual(self.do(bob, 'guild_join', guild=owls.pk)['result'], {'asked': True})
        self.do(bob, 'guild_join', guild=owls.pk)
        self.do(bob, 'guild_join', guild=suns.pk)
        self.assertEqual(GuildRequest.objects.count(), 2)
        request = self.see(ann)['guilds']['mine']['requests'][0]
        self.refuse(cat, 'guild_answer', 'no longer ask', request=request['id'], yes=True)
        self.refuse(bob, 'guild_answer', 'not in a guild', request=request['id'], yes=True)
        self.do(ann, 'guild_answer', request=request['id'], yes=True)
        self.refuse(ann, 'guild_answer', 'no longer ask', request=request['id'], yes=True)
        # What he asked the other guild for is gone.
        self.assertEqual(self.see(cat)['guilds']['mine']['requests'], [])
        self.refuse(bob, 'guild_join', 'You are in a guild', guild=suns.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GuildMember.objects.create(guild=suns, settler=bob, joined=0)
        self.do(self.player(), 'guild_join', guild=owls.pk)
        eve = GuildRequest.objects.get().settler
        self.do(ann, 'guild_answer', request=GuildRequest.objects.get().pk, yes='true')
        self.assertFalse(GuildRequest.objects.exists() or GuildMember.objects.filter(settler=eve).exists())
        self.do(eve, 'guild_join', guild=owls.pk)
        self.do(eve, 'guild_withdraw', guild=owls.pk)
        self.assertFalse(GuildRequest.objects.exists())

    def test_strange_ids(self):
        ann, owls = self.guild()
        bob = self.player(coin=10)
        for wrong in (None, '1', [1], {}, -1, 0, 1.5, 10**40, float('inf'), float('nan'), True):
            self.refuse(bob, 'guild_join', 'no longer there', guild=wrong)
            self.refuse(ann, 'guild_kick', 'no longer in', member=wrong)
            self.refuse(ann, 'guild_promote', 'no longer in', member=wrong)
            self.refuse(ann, 'guild_answer', 'no longer ask', request=wrong)
            self.refuse(ann, 'banner', 'no such region', region=wrong, coins=5)
            self.refuse(ann, 'vote', 'three stalls', good=wrong)
        self.refuse(ann, 'banner', 'at least 1', region='berry', coins='0.5')
        self.refuse(bob, 'banner', 'not in a guild', region='berry', coins=5)
        for name in ('guild_leave', 'guild_kick', 'guild_promote', 'guild_open'):
            self.refuse(bob, name, 'not in a guild')

    def test_guilds_of_another_town(self):
        other = self.open_land()
        ann = self.player(land=other, coin=200)
        self.do(ann, 'guild_found', name='Moon Owls', crest=1)
        self.refuse(self.player(), 'guild_join', 'no longer there', guild=Guild.objects.get().pk)
        self.guild('Moon Owls')

    def test_full(self):
        ann, owls = self.guild()
        late = self.player()
        self.do(ann, 'guild_open', open=False)
        self.do(late, 'guild_join', guild=owls.pk)
        self.do(ann, 'guild_open', open=True)
        for _i in range(19):
            self.do(self.player(), 'guild_join', guild=owls.pk)
        self.refuse(self.player(), 'guild_join', 'full', guild=owls.pk)
        self.refuse(ann, 'guild_answer', 'full', request=GuildRequest.objects.get().pk, yes=True)
        self.assertEqual(owls.members.count(), 20)

    def test_leading(self):
        ann, owls = self.guild()
        bob, cat = self.player(), self.player()
        for one in (bob, cat):
            self.wait(5)
            self.do(one, 'guild_join', guild=owls.pk)
        ids = {one.settler_id: one.pk for one in owls.members.all()}
        self.refuse(bob, 'guild_kick', 'Only the leader', member=ids[cat.pk])
        self.refuse(ann, 'guild_kick', 'That is you', member=ids[ann.pk])
        self.do(ann, 'guild_promote', member=ids[cat.pk])
        self.refuse(ann, 'guild_kick', 'Only the leader', member=ids[bob.pk])
        self.do(cat, 'guild_kick', member=ids[ann.pk])
        # Sent away: also an open guild has to be asked.
        self.assertEqual(self.do(ann, 'guild_join', guild=owls.pk)['result'], {'asked': True})
        self.do(cat, 'guild_answer', request=GuildRequest.objects.get().pk, yes=True)
        self.do(cat, 'guild_leave')
        self.assertEqual(owls.members.get(is_leader=True).settler, bob)  # there for longer than Ann, who came back
        self.do(bob, 'guild_leave')
        self.refuse(bob, 'guild_leave', 'not in a guild')
        chest = self.has('chest')
        with take_turn(self.land) as turn:
            turn.move('chest', owls.owner, COIN, 7)
            turn.note('test')
        self.do(ann, 'guild_leave')
        self.assertEqual((self.has(owls.owner), self.has('chest')), (0, chest))
        self.assertIsNotNone(Guild.objects.get().ended)
        self.guild('Moon Owls')  # the name is free again

    def test_nobody_is_shown_by_username(self):
        ann, owls = self.guild(leader=self.player('secretname', coin=500))
        bob = self.player('hiddenname')
        self.quib(bob, power=6000)
        best = self.quib(bob, power=20_000)
        self.do(bob, 'guild_join', guild=owls.pk)
        mine = self.see(ann)['guilds']['mine']
        self.assertEqual([one['power'] for one in mine['members']], [0, 260])
        self.assertEqual(mine['members'][1]['quib']['id'], best.pk)
        text = str({**self.see(ann), 'me': None}) + str(list(Event.objects.values_list('data', flat=True)))
        self.assertNotIn('secretname', text)
        self.assertNotIn('hiddenname', text)


class WarTests(GuildCase):
    def test_a_round(self):
        ann, owls = self.guild()
        bob = self.player(coin=1000)
        self.do(bob, 'guild_join', guild=owls.pk)
        self.dues('berry', 50)
        chest = self.has('chest')
        self.do(ann, 'banner', region='berry', coins=100)
        self.do(ann, 'banner', region='berry', coins='200')
        self.do(bob, 'banner', region='berry', coins=100)
        self.assertEqual(self.region('berry', ann)['mine'], '300')
        self.wait(ROUND)
        # Nobody held it in the first round.
        self.assertEqual(self.has('chest'), chest + 50 * SATS)
        self.assertEqual(self.region('berry')['holder']['name'], 'Moon Owls')
        self.assertEqual(self.has(ann), 700 * SATS)
        self.wait(DAY - 1)
        self.assertEqual(self.has(ann), 700 * SATS)
        self.wait(1)
        self.assertEqual((self.has(ann), self.has(bob)), (1000 * SATS, 1000 * SATS))
        self.dues('berry', 100)
        self.dues('timber', 9)
        self.refuse(ann, 'guild_collect', 'nothing to collect')
        self.wait(2 * DAY)
        self.assertEqual(self.has(owls.owner), 30 * SATS)
        self.assertEqual(self.see(ann)['guilds']['to_collect'], '52.5')
        self.do(ann, 'guild_collect')
        self.refuse(ann, 'guild_collect', 'nothing to collect')
        self.do(bob, 'guild_collect')
        self.assertEqual((self.has(ann), self.has(bob)), (int(1052.5 * SATS), int(1017.5 * SATS)))
        # Nobody planted a banner in the second round.
        self.assertIsNone(self.region('berry')['holder'])
        past = self.see()['guilds']['past']
        self.assertEqual([one['round'] for one in past], [2, 1])
        self.assertEqual((past[0]['regions'][0]['paid'], past[1]['regions'][0]['winner']['name']), ('100', 'Moon Owls'))

    def test_time_counts(self):
        ann, owls = self.guild()
        cat, suns = self.guild('Sun Cats', self.player(coin=100_100))
        self.do(ann, 'banner', region='lodge', coins=500)
        self.wait(ROUND - 60)
        self.do(cat, 'banner', region='lodge', coins=100_000)
        stands = self.region('lodge', cat)['stands']
        self.assertEqual([one['name'] for one in stands], ['Moon Owls', 'Sun Cats'])
        self.assertEqual((stands[0]['strength'], stands[1]['is_mine'], stands[1]['coins']), ('500', True, '100000'))
        self.wait(60)
        self.assertEqual(self.region('lodge')['holder']['id'], owls.pk)

    def test_guards_add_a_little(self):
        ann, owls = self.guild()
        cat, suns = self.guild('Sun Cats')
        self.do(ann, 'banner', region='berry', coins=100)
        self.do(cat, 'banner', region='berry', coins=81)
        self.do(cat, 'banner', region='timber', coins=100)
        self.do(ann, 'banner', region='timber', coins=121)
        with patch('Frontier.watch.guard_power', lambda turn, settler: 900_000 if settler == cat else 0, create=True):
            self.guard(cat)
            self.assertEqual(self.region('berry')['stands'][1]['strength'], '97.2')
            self.assertEqual(self.region('timber')['stands'][1]['strength'], '120')
            self.do(cat, 'banner', region='berry', coins=3)
            self.wait(ROUND)
        self.assertEqual((self.region('berry')['holder']['id'], self.region('timber')['holder']['id']), (suns.pk, owls.pk))

    def test_ties(self):
        ann, owls = self.guild()
        cat, suns = self.guild('Sun Cats')
        self.do(cat, 'banner', region='berry', coins=10)
        self.do(ann, 'banner', region='berry', coins=10)
        self.wait(ROUND)
        self.assertEqual(self.region('berry')['holder']['id'], suns.pk)
        self.do(ann, 'banner', region='berry', coins=10)
        self.do(cat, 'banner', region='berry', coins=10)
        self.wait(ROUND)
        self.assertEqual(self.region('berry')['holder']['id'], suns.pk)

    def test_who_left_keeps_the_part_that_they_won(self):
        ann, owls = self.guild()
        bob = self.player(coin=100)
        self.do(bob, 'guild_join', guild=owls.pk)
        self.do(ann, 'banner', region='harbour', coins=100)
        self.do(bob, 'banner', region='harbour', coins=100)
        self.do(ann, 'guild_kick', member=owls.members.get(settler=bob).pk)
        new = self.player()
        self.do(new, 'guild_join', guild=owls.pk)
        self.assertEqual(self.see(bob)['guilds']['banners'][0]['coins'], '100')
        self.wait(ROUND)
        self.dues('harbour', 10)
        self.wait(ROUND)
        found = [self.see(one)['guilds']['to_collect'] for one in (ann, bob, new)]
        self.assertEqual((found, self.has(bob)), (['3.5', '3.5', '0'], 100 * SATS))

    def test_the_treasury_plants(self):
        ann, owls = self.guild()
        bob = self.player(coin=100)
        self.do(bob, 'guild_join', guild=owls.pk)
        with take_turn(self.land) as turn:
            turn.move('chest', owls.owner, COIN, 40 * SATS)
            turn.note('test')
        self.refuse(bob, 'banner', 'Only the leader', region='berry', coins=30, from_treasury=True)
        self.refuse(ann, 'banner', 'only 40', region='berry', coins=41, from_treasury=True)
        self.do(ann, 'banner', region='berry', coins=20, from_treasury=True)
        self.do(ann, 'banner', region='berry', coins=10, from_treasury=True)
        self.do(bob, 'banner', region='berry', coins=10)
        self.assertEqual(self.region('berry', ann)['treasury'], '30')
        self.wait(ROUND)
        self.dues('berry', 100)
        self.wait(ROUND)
        # Three quarters of the banners were the guild's own: a tiny banner of a member doesn't get all.
        self.assertEqual((self.see(bob)['guilds']['to_collect'], self.has(owls.owner)), ('17.5', int(122.5 * SATS)))

    def test_a_guild_that_ends(self):
        ann, owls = self.guild()
        cat, suns = self.guild('Sun Cats')
        with take_turn(self.land) as turn:
            turn.move('chest', owls.owner, COIN, 40 * SATS)
            turn.note('test')
        self.do(ann, 'banner', region='berry', coins=100)
        self.do(ann, 'banner', region='berry', coins=40, from_treasury=True)
        self.wait(ROUND)
        self.do(ann, 'banner', region='berry', coins=100)
        self.do(cat, 'banner', region='berry', coins=1)
        self.do(ann, 'guild_leave')
        self.assertTrue(self.region('berry')['holder']['has_ended'])
        self.dues('berry', 14)
        chest = self.has('chest')
        self.wait(ROUND)
        # The coins of the treasury and its part go to the town, those of Ann to her.
        self.assertEqual(self.has('chest'), chest + 40 * SATS + 7 * SATS)
        self.assertEqual(self.see(ann)['guilds']['to_collect'], '7')
        self.assertEqual(self.region('berry')['holder']['id'], suns.pk)
        self.wait(DAY)
        self.assertEqual(self.has(ann), 1000 * SATS)

    def test_silence_for_weeks(self):
        ann, owls = self.guild()
        self.do(ann, 'banner', region='berry', coins=100)
        self.wait(ROUND)
        self.do(ann, 'banner', region='timber', coins=100)
        self.dues('berry', 10)
        self.dues('timber', 10)
        chest = self.has('chest')
        self.wait(100 * DAY + 5)
        self.assertEqual(self.has(ann), 1000 * SATS)
        self.assertEqual((self.has('chest'), self.has(owls.owner)), (chest + 10 * SATS, 3 * SATS))
        self.assertEqual(self.see(ann)['guilds']['to_collect'], '7')
        # Round 3 was the last that something came of. The empty ones after it are not kept, but counted.
        self.assertEqual([one['round'] for one in self.see()['guilds']['past']], [3, 2, 1])
        war = War.objects.get(is_over=False)
        self.assertEqual((war.number, war.ends - self.time), (35, 2 * DAY - 5))
        self.assertEqual(Council.objects.get().ends - self.time, 15 * WEEK - 103 * DAY - 5)

    def test_quiet_ticks_are_cheap(self):
        with take_turn(self.land) as turn, self.assertNumQueries(5):
            guilds.tick(turn)

    def test_an_answer_that_got_lost(self):
        ann, _owls = self.guild()
        for _i in range(2):
            self.do(ann, 'banner', region='berry', coins=100, key='same')
        self.assertEqual(self.has(ann), 900 * SATS)


class WholeTownTests(TownCase):
    """With every other part of the game at work."""

    def test_fees_reach_the_guild(self):
        ann = self.player(coin=5000)
        play.act(self.land, ann.user, 'guild_found', {'name': 'Moon Owls', 'crest': 0})
        self.do(ann, 'guard', resident=self.quib(ann).pk)
        self.do(ann, 'banner', region='berry', coins=10)
        self.do(ann, 'vote', good='timber')
        self.wait(ROUND)
        self.do(ann, 'trade', good='berry', side='buy', amount=1000, least=1)
        brought = self.has('dues:berry')
        self.assertGreater(brought, 0)
        self.wait(ROUND)
        self.assertEqual(self.has(Guild.objects.get().owner), brought - brought * 7 // 10)
        self.do(ann, 'guild_collect')
        self.wait(DAY)
        self.assertGreater(int(Council.objects.get(is_over=True).paid['timber']), 0)


class CouncilTests(GuildCase):
    CHOSEN = {'council_percent': 1}

    def test_a_week(self):
        ann, bob, cat = self.player(), self.player(), self.player()
        for one, good in ((ann, 'berry'), (ann, 'crystal'), (bob, 'timber'), (cat, 'berry')):
            self.do(one, 'vote', good=good)
        self.guard(ann, 30_000)
        late = self.guard(bob, 5000)
        self.assertEqual(self.see(ann)['guilds']['council']['votes']['crystal']['percent'], 85.7)
        Resident.objects.filter(pk=late.pk).update(settler=cat)  # sold: it counts once, for whoever has it at the end
        given = []
        budget = self.has('chest') // 100
        with patch('Frontier.guilds.market.reward', lambda turn, good, sats: given.append((good, sats)) or sats):
            self.wait(3 * WEEK)
        self.assertEqual(given, [('berry', budget // 7), ('crystal', budget * 6 // 7)])
        council = self.see(ann)['guilds']['council']
        self.assertEqual((council['mine'], council['last']['timber'], council['left']), ('', '0', WEEK))

    def test_votes_without_guards_pay_nothing(self):
        self.do(self.player(), 'vote', good='berry')
        chest = self.has('chest')
        self.wait(WEEK)
        self.assertEqual(self.has('chest'), chest)

    def test_the_stalls_get_it(self):
        with take_turn(self.land) as turn:
            market.begin(turn)
        ann = self.player()
        self.guard(ann)
        self.do(ann, 'vote', good='berry')
        chest = self.has('chest')
        self.wait(WEEK)
        self.assertEqual(self.has('bonus:berry'), chest // 100)


class AnythingGoesTests(GuildCase):
    """Random players for weeks. Whatever happens, everybody gets every banner back and every fee ends up somewhere."""

    def test_anything(self):
        for seed in range(4):
            with self.subTest(seed=seed):
                self.land = self.open_land()
                self.play(random.Random(seed))

    def play(self, dice):
        people = [self.player(coin=1000) for _i in range(7)]
        for one in people[:3]:
            self.guard(one, dice.randint(5000, 50_000))
        fees = spent = 0
        for step in range(130):
            one = dice.choice(people)
            living = list(Guild.objects.filter(land=self.land, ended=None))
            member = GuildMember.objects.filter(settler=one).first()
            team = [pk for pk in member.guild.members.values_list('pk', flat=True)] if member else [0]
            asking = GuildRequest.objects.filter(guild__land=self.land).values_list('pk', flat=True)
            name = dice.choice(['guild_found', 'guild_join', 'guild_join', 'guild_leave', 'guild_kick', 'guild_promote', 'guild_open',
                                'guild_answer', 'guild_answer', 'guild_collect', 'vote', *['banner'] * 6])
            data = {
                'name': f'Guild {dice.choice("abcdef")}', 'crest': 1, 'guild': dice.choice(living).pk if living else 0,
                'member': dice.choice(team), 'open': dice.random() < 0.7, 'request': dice.choice([0, *asking]), 'yes': dice.random() < 0.8,
                'region': dice.choice(list(guilds.REGIONS)), 'coins': dice.choice([1, 7.77777777, 50, 200]),
                'from_treasury': dice.random() < 0.2, 'good': dice.choice(['berry', 'timber']),
            }
            try:
                self.do(one, name, **data)
                spent += 100 * (name == 'guild_found')
            except TownError:
                pass
            if dice.random() < 0.4:
                sats = dice.randint(1, 10**10)
                self.dues(dice.choice(list(guilds.REGIONS)), sats / SATS)
                fees += 1
            if dice.random() < 0.5:
                self.wait(dice.choice([60, HOUR, DAY // 2, DAY, 2 * DAY, ROUND, 11 * DAY]) if step % 40 else 5 * WEEK)
            self.check(people)
        self.wait(5 * WEEK)
        self.check(people)
        self.assertFalse(Banner.objects.filter(land=self.land, is_back=False).exists())
        for region in guilds.REGIONS:
            self.assertEqual(self.has(f'dues:{region}'), 0)
        for one in people:
            try:
                self.do(one, 'guild_collect')
            except TownError:
                pass
        for banner in Banner.objects.filter(land=self.land):
            self.assertEqual(self.has(banner.owner), 0)
        # Nobody has less than they came with, but for the price of guilds.
        coins = sum(self.has(one) for one in people)
        pay = sum(Line.objects.filter(land=self.land, event__kind='guild_collect').values_list('sats', flat=True))
        self.assertEqual(coins, 7000 * SATS - spent * SATS + pay)
        self.assertGreater(pay, 0)
        self.assertGreater(fees, 0)
        paid = sum(Front.objects.filter(war__land=self.land).values_list('paid_sats', flat=True))
        self.assertEqual(paid, sum(Line.objects.filter(land=self.land, event__kind='fees').values_list('sats', flat=True)))

    def check(self, people):
        for guild in Guild.objects.filter(land=self.land):
            size = guild.members.count()
            self.assertEqual((size > 0, guild.members.filter(is_leader=True).count()), (guild.ended is None, int(size > 0)))
            if guild.ended is not None:
                self.assertEqual(self.has(guild.owner), 0)
        for banner in Banner.objects.filter(land=self.land):
            self.assertEqual(self.has(banner.owner), banner.pay_sats + (0 if banner.is_back else banner.sats))
            self.assertTrue(banner.is_back or banner.back_at > self.time)
