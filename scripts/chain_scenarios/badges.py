"""Badges, members-only coins, freezing, news channels and creator earnings, read back from the node."""
import time
from decimal import Decimal

from e2e_regtest import MODE, check


def run(world):
    from Tome.rpc_client import using_network_mode
    with using_network_mode(MODE):
        return Badges(world).use_everything()


class Badges:
    def __init__(self, world):
        self.world, self.node = world, world.node
        self.owner, self.friend, self.stranger = world.operator, world.seller, world.buyer

    def send(self, account, build, kind='test'):
        from Chain.actions import perform
        action = perform(account.user, kind, 'badges', build)
        self.world.mine()
        check(self.node.confirmations(action.txid) == 1, f'{action.txid} is not in a block')
        return action

    def refused(self, account, build, reason):
        from Chain.actions import perform
        from Chain.chain import ChainError
        try:
            perform(account.user, 'test', 'badges', build())
        except ChainError as exc:
            check(reason in str(exc), f'refused with "{exc}", expected "{reason}"')
        else:
            check(False, f'the network accepted this, expected "{reason}"')

    def use_everything(self):
        self.transactions()
        self.clubs()
        self.news()
        self.across_copies()
        return 'badges, rules, freezing, trades, clubs, news channels, joining from another copy' + (', creator earnings' if self.world.has_tolls else '')

    def transactions(self):
        """What AtomicTransaction can do, one by one."""
        from Chain.chain import AtomicTransaction, user_party
        from Wallet.rpc import create_and_send_asset_transfer_transaction
        node = self.node
        owner, friend, stranger = (user_party(account.user) for account in (self.owner, self.friend, self.stranger))

        def build(fill, payer=owner):
            transaction = AtomicTransaction(payer)
            fill(transaction)
            return transaction

        self.send(self.owner, build(lambda t: t.issue_asset('qualifier', '#CREW', owner.change, quantity=3)))
        check(Decimal(node.asset(owner.change, '#CREW')) == 3, 'the badge was not made')
        self.send(self.owner, build(lambda t: t.issue_asset('sub_qualifier', '#CREW/#GOLD', owner.change, owner=owner)))
        self.send(self.owner, build(lambda t: t.tag(owner, '#CREW', [owner.change, self.friend.address])))
        check(node.rpc('checkaddresstag', self.friend.address, '#CREW') is True, 'the badge did not arrive')
        self.refused(self.owner, lambda: build(lambda t: t.tag(owner, '#CREW', [self.friend.address])), 'has that badge already')
        self.refused(self.owner, lambda: build(lambda t: t.tag(owner, '#CREW', [self.stranger.address], remove=True)), 'does not have')

        issue = {'quantity': 1000, 'units': 2, 'owner': owner, 'reissuable': True, 'rule': 'CREW'}
        self.send(self.owner, build(lambda t: t.issue_asset('restricted', '$APPLES', owner.change, **issue)))
        check(node.rpc('getverifierstring', '$APPLES') == 'CREW', 'the rule is missing')

        def give(to, amount=5, payer=owner):
            return build(lambda t: t.move(payer, to, '$APPLES', amount), payer)
        self.send(self.owner, give(self.friend.address))
        self.refused(self.owner, lambda: give(self.stranger.address), 'can only be held by people with the badge #CREW')
        # The badge under it counts for the rule.
        self.send(self.owner, build(lambda t: t.tag(owner, '#CREW/#GOLD', [self.stranger.address])))
        self.send(self.owner, give(self.stranger.address))
        txid = create_and_send_asset_transfer_transaction(
            self.friend.address, self.owner.address, '$APPLES', Decimal('1.25'), wif_keys=[self.friend.wif],
        )
        self.world.mine()
        check(node.confirmations(txid['txid']) == 1, 'the wallet could not send a members-only coin')

        coin = '$APPLES'
        self.send(self.owner, build(lambda t: t.freeze(owner, coin, [self.friend.address])))
        self.refused(self.friend, lambda: give(self.owner.address, 1, friend), 'has frozen it')
        self.send(self.owner, build(lambda t: t.freeze(owner, coin, [self.friend.address], end=True)))
        self.send(self.owner, build(lambda t: t.freeze(owner, coin)))
        self.refused(self.friend, lambda: give(self.owner.address, 1, friend), 'has paused')
        self.send(self.owner, build(lambda t: t.freeze(owner, coin, end=True)))
        self.send(self.friend, give(self.owner.address, 1, friend))

        before = Decimal(node.asset(owner.change, coin))
        self.send(self.owner, build(lambda t: t.reissue_asset(coin, owner.change, Decimal('10.5'), owner=owner, rule='CREW')))
        check(Decimal(node.asset(owner.change, coin)) - before == Decimal('10.5'), 'no more was made')
        self.send(self.owner, build(lambda t: t.reissue_asset(coin, owner.change, 0, owner=owner, rule='true')))
        check(node.rpc('getverifierstring', coin) == 'true', 'the rule did not change')
        self.send(self.owner, build(lambda t: t.tag(owner, '#CREW', [self.friend.address], remove=True)))
        check(node.rpc('checkaddresstag', self.friend.address, '#CREW') is False, 'the badge is still there')

        # A badge can carry its proof: keeper's marks (Quibloom/marks.py) send theirs as the message of the badge, paid by the player.
        proof = 'QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG'
        action = self.send(self.stranger, build(lambda t: t.tag(owner, '#CREW/#GOLD', [self.owner.address], message=proof), stranger))
        decoded = node.rpc('getrawtransaction', action.txid, True)
        check(any(out['scriptPubKey'].get('asset', {}).get('message') == proof for out in decoded['vout']), 'the badge carries no proof')
        check(node.rpc('checkaddresstag', self.owner.address, '#CREW/#GOLD') is True, 'the badge with a proof did not arrive')

        if self.world.has_tolls:
            self.earnings(owner, build)

    def clubs(self):
        """Clubs and members-only coins through their pages."""
        from Clubs.models import Club, JoinRequest
        world, node = self.world, self.node
        owner, friend, stranger = self.owner, self.friend, self.stranger
        world.post(owner, 'club_new', {
            'name': 'readers', 'title': 'The readers', 'about': 'We read.', 'joining': 'open', 'price': '12.5',
        }, expect='is being made')
        world.confirm('badge_new')
        club = Club.objects.get(badge='#READERS')

        # Paid by the one who joins, all in one step.
        before = [node.evr(account.address) for account in (owner, friend)]
        world.post(friend, 'club', {'do': 'join', 'price': '12.5'}, [club.pk], expect='You are joining')
        action = world.confirm('club_join')
        paid = [node.evr(account.address) - old for account, old in zip((owner, friend), before, strict=True)]
        check(node.rpc('checkaddresstag', friend.address, '#READERS') is True, 'the badge did not arrive')
        check(paid[0] >= Decimal('12.5'), f'the owner got {paid[0]}')
        check(paid[1] == -Decimal('12.6') - action.fee_evr, f'the new member paid {-paid[1]}, with a fee of {action.fee_evr}')
        world.post(friend, 'club', {'do': 'join', 'price': '12.5'}, [club.pk], expect='in this club already')
        check('You are a member' in world.page(friend, 'club', [club.pk]), 'the page does not say that they are in')

        # A level, given by hand.
        world.post(owner, 'club_manage', {'do': 'level', 'name': 'gold'}, [club.pk], expect='is being made')
        world.confirm('badge_new')
        world.post(owner, 'club_manage', {'do': 'give', 'badge': '#READERS/#GOLD', 'address': friend.address}, [club.pk], expect='on its way')
        world.confirm('badge_give')
        check('#READERS/#GOLD' in world.page(friend, 'club', [club.pk]), 'the level is not shown')

        # Asking first.
        terms = {'do': 'save', 'title': 'The readers', 'about': '', 'price': '0'}
        world.post(owner, 'club_manage', {**terms, 'joining': 'ask'}, [club.pk], expect='Saved')
        world.post(stranger, 'club', {'do': 'join', 'price': '0'}, [club.pk], expect='does not let people join')
        world.post(stranger, 'club', {'do': 'ask', 'note': 'I like books'}, [club.pk], expect='You asked to join')
        check('I like books' in world.page(owner, 'club_manage', [club.pk]), 'the owner does not see the request')
        world.post(owner, 'club_manage', {'do': 'accept', 'request': JoinRequest.objects.get().pk}, [club.pk], expect='on its way')
        world.confirm('badge_give')
        world.post(stranger, 'club', {'do': 'leave'}, [club.pk], expect='You are leaving')
        world.confirm('club_leave')
        check(node.rpc('checkaddresstag', stranger.address, '#READERS') is False, 'the badge is still there')
        response = world.client(stranger).post(f'/clubs/{club.pk}/manage/', {'do': 'give', 'badge': '#READERS', 'address': stranger.address})
        check(response.status_code == 404, 'someone else could manage the club')

        # A coin for the club, made with the form that everybody uses.
        world.post(owner, 'club_manage', {'do': 'give', 'badge': '#READERS', 'address': owner.address}, [club.pk], expect='on its way')
        world.mine()
        world.post(owner, 'asset_creation_wizard', {
            'asset_kind': 'restricted', 'parent_asset': 'TICKETS', 'quantity': '50', 'units': '0', 'reissuable': 'on',
            'verifier_string': '#READERS', 'details_mode': 'none', 'execution_mode': 'broadcast',
        }, expect='was sent to the blockchain')
        world.mine()
        coin = '$TICKETS'
        page = world.page(owner, 'member_coin', [coin])
        check('people with the badge #READERS' in page and 'Only you can change this' in page, 'the coin page is wrong')
        check('Not yet.' in world.page(stranger, 'member_coin', [coin]), 'the page does not say what is missing')
        self.trade_members_only(coin)
        world.post(owner, 'member_coin', {'do': 'more', 'amount': '5'}, [coin], expect='Made 5 more')
        world.mine()
        check(Decimal(str(node.rpc('getassetdata', coin)['amount'])) == 55, 'no more was made')
        world.post(owner, 'member_coin', {'do': 'freeze', 'address': friend.address}, [coin], expect='Froze')
        world.mine()
        check('Unfreeze' in world.page(owner, 'member_coin', [coin]), 'the page does not show who is frozen')
        world.post(owner, 'member_coin', {'do': 'unfreeze', 'address': friend.address}, [coin], expect='Unfroze')
        world.mine()
        world.post(stranger, 'member_coin', {'do': 'pause'}, [coin], expect='Only whoever controls')
        world.post(owner, 'member_coin', {'do': 'rule', 'who': 'anyone'}, [coin], expect='is now for anyone')
        world.mine()
        for name in ('clubs', 'member_coins', 'club_new'):
            world.page(owner, name)
        check('#READERS' in world.page(owner, 'clubs', query={'address': friend.address}), 'looking an address up shows nothing')
        world.post(owner, 'club_manage', {**terms, 'joining': 'open', 'price': '3'}, [club.pk], expect='Saved')

    def trade_members_only(self, coin):
        """A coin with a rule can be sent and sold, but only to people who pass."""
        self.world.send_asset(self.owner, self.friend, coin, Decimal('10'))
        self.world.mine()
        check(Decimal(self.node.asset(self.friend.address, coin)) == 10, 'the coin did not arrive')
        pair = self.offer_on_market(self.friend, coin, '10', '2')
        self.buy(self.stranger, pair, '2', expect='can only be held by people with the badge #READERS')
        check('can only be held by people with the badge #READERS' in self.world.page(self.stranger, 'dex_orderbook', [pair.pair_slug]), 'the market does not say who can buy')
        self.buy(self.owner, pair, '2', expect='executed successfully')
        self.world.mine()
        check(Decimal(self.node.asset(self.friend.address, coin)) == 8, 'the sale did not happen')

    def offer_on_market(self, seller, coin, price, quantity):
        from django.contrib.messages import get_messages
        from Listings.models import LimitOrder, TradingPair
        pair, _created = TradingPair.objects.get_or_create(base_token=coin, quote_token='EVR', network_mode=MODE)
        response = self.world.client(seller).post('/listings/dex/limit-order/', {
            'pair_id': pair.pk, 'side': 'sell', 'price': price, 'quantity': quantity,
        })
        shown = [str(message) for message in get_messages(response.wsgi_request)]
        check(LimitOrder.objects.filter(trading_pair=pair, status='pending').exists(), f'no order was placed: {shown}')
        self.world.mine()
        return pair

    def buy(self, buyer, pair, quantity, expect):
        from django.contrib.messages import get_messages
        response = self.world.client(buyer).post('/listings/dex/market-order/', {'pair_id': pair.pk, 'side': 'buy', 'quantity': quantity})
        shown = [str(message) for message in get_messages(response.wsgi_request)]
        check(any(expect in message for message in shown), f'buying said {shown}, expected "{expect}"')

    def news(self):
        """A creator hands a news channel to a friend, who posts with it. Another copy finds that on the network."""
        import uuid

        from Announcements import reader
        from Announcements.models import Announcement, ReadPosition
        from django.core.cache import cache
        world, channel = self.world, 'READERS.NEWS~DAILY'
        root = channel.partition('~')[0]
        cid = world.ipfs.upload(b'{}').cid
        world.issue('main', root, quantity='1', units=0, reissuable=True)
        world.issue('messaging_channel', channel, ipfs_hash=cid)
        world.send_asset(self.owner, self.friend, channel, 1)
        world.mine()
        world.post(self.friend, 'sync_balance')
        form = {'title': 'From the channel', 'message': 'Hello readers', 'understood': 'on'}
        world.post(self.friend, 'announcement_create', {**form, 'post_id': str(uuid.uuid4()), 'asset': channel}, expect='is published')
        world.mine()
        check(self.node.asset(self.friend.address, channel) == 1, 'the channel was lost')
        posted = Announcement.objects.get()
        check(channel.partition('~')[2] in world.page(self.friend, 'explorer_asset_detail', [root]), 'the page does not name the channel')

        # As a copy that knows nothing of it: only the network and IPFS are left.
        Announcement.objects.all().delete()
        ReadPosition.objects.all().delete()
        for _round in range(2):
            cache.clear()
            reader.read_all()
        found = Announcement.objects.get()
        check((found.title, found.body, found.txid, found.channel) == ('From the channel', 'Hello readers', posted.txid, channel), f'read {found}')
        check('From the channel' in world.page(self.friend, 'announcements'), 'the news is not shown')

    def across_copies(self):
        """Someone on another copy joins, leaves, and asks to join a club that is here."""
        from contextlib import ExitStack
        from types import SimpleNamespace
        from unittest.mock import patch

        from Clubs.models import Club, JoinRequest
        from DeFi import calls
        from django.conf import settings
        from e2e_regtest import SecondSite
        from chain_scenarios.others import Both, SiteRelay

        world, node, club = self.world, self.node, Club.objects.get(badge='#READERS')
        relay = SiteRelay()
        with ExitStack() as after:
            after.callback(relay.server.close)
            after.enter_context(patch.object(settings, 'EVRLIGHT_RELAYS', [relay.url]))
            after.enter_context(patch.object(settings, 'ALLOWED_HOSTS', ['*']))
            other = SecondSite(node, relay, node.datadir / 'club-site')
            after.callback(other.stop)
            both = Both(world, other)
            world.send_evr(world.operator, SimpleNamespace(address=other.address), Decimal('50'))
            world.mine()
            both.settle()
            ref = both.ref('club', club.pk)
            check('The readers' in other.ask('chain_page', 'clubs'), 'the other site does not show the club')
            check('On another DeFi Tome site' in other.ask('chain_page', 'club', ref), 'the page does not say where it is')
            evr, = both.there('club', {'do': 'join', 'price': '3'}, ref, coins=('EVR',))
            check(node.rpc('checkaddresstag', other.address, '#READERS') is True, 'the badge did not arrive there')
            check(Decimal('3.1') < -evr < Decimal('3.2'), f'joining from there cost {-evr}')
            both.there('club', {'do': 'leave'}, ref)
            check(node.rpc('checkaddresstag', other.address, '#READERS') is False, 'the badge is still there')

            Club.objects.filter(pk=club.pk).update(joining=Club.ASK)
            club.refresh_from_db()
            club.save()
            both.settle()
            with calls.answering():
                time.sleep(2)  # questions from before it listens are not answered
                said = other.ask('house_post', 'club', {'do': 'ask', 'note': 'Hello from afar'}, ref)
            check(any('You asked to join' in text for text in said), f'asking from there said {said}')
            asked = JoinRequest.objects.get(address=other.address)
            check(asked.note == 'Hello from afar' and asked.site, 'the request is not complete')
            world.post(self.owner, 'club_manage', {'do': 'accept', 'request': asked.pk}, [club.pk], expect='on its way')
            world.mine()
            check(node.rpc('checkaddresstag', other.address, '#READERS') is True, 'the accepted person has no badge')

    def earnings(self, owner, build):
        """A creator is paid each time a coin or an item moves, whichever way it moves."""
        from Wallet.rpc import create_and_send_asset_transfer_transaction
        node, creator = self.node, node_address(self.node)
        for kind, name, more in (
            ('main', 'TOLLCOIN', {'quantity': 1000, 'units': 2, 'reissuable': True}),
            ('sub', 'TOLLCOIN/SUB', {'quantity': 10, 'units': 0, 'owner': owner}),
            ('unique', 'TOLLCOIN#ART', {'owner': owner}),
        ):
            cid = 'QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG' if kind != 'sub' else ''
            self.send(self.owner, build(lambda t: t.issue_asset(
                kind, name, owner.change, toll='0.5', toll_address=creator, metadata_cid=cid, **more,
            )))
            data = node.rpc('getassetdata', name)
            check(Decimal(str(data['toll_amount'])) == Decimal('0.5') and data['toll_address'] == creator, f'{data}')
            before, amount = node.evr(creator), 1 if kind != 'main' else 4
            self.send(self.owner, build(lambda t: t.move(owner, self.friend.address, name, amount)))
            check(node.evr(creator) - before == Decimal('0.5') * amount, f'{name}: the creator got {node.evr(creator) - before}')
            txid = create_and_send_asset_transfer_transaction(
                self.friend.address, self.stranger.address, name, amount, wif_keys=[self.friend.wif],
            )
            self.world.mine()
            check(node.confirmations(txid['txid']) == 1, f'the wallet could not send {name}')
            check(node.evr(creator) - before == amount, f'{name}: the creator was not paid by the wallet')
        self.earn_from_trades(creator)

    def earn_from_trades(self, creator):
        """The toll is paid by the buyer on the market, and when an item is offered and swapped."""
        world, node = self.world, self.node
        world.post(self.owner, 'asset_creation_wizard', {
            'asset_kind': 'main', 'asset_name': 'EARNER', 'quantity': '100', 'units': '0', 'toll': '0.25',
            'details_mode': 'none', 'execution_mode': 'broadcast',
        }, expect='was sent to the blockchain')
        world.mine()
        data = node.rpc('getassetdata', 'EARNER')
        check(Decimal(str(data['toll_amount'])) == Decimal('0.25') and data['toll_address'] == self.owner.address, f'{data}')
        world.send_asset(self.owner, self.friend, 'EARNER', 10)
        world.mine()
        pair = self.offer_on_market(self.friend, 'EARNER', '3', '8')
        before = node.evr(self.owner.address)
        self.buy(self.stranger, pair, '8', expect='executed successfully')
        world.mine()
        check(node.asset(self.stranger.address, 'EARNER') == 8, 'the sale did not happen')
        check(node.evr(self.owner.address) - before == 2, f'the creator got {node.evr(self.owner.address) - before} from the sale')
        note = 'gets 0.25 EVR for each one that is sent'
        check(note in world.page(self.stranger, 'dex_orderbook', [pair.pair_slug]), 'the market does not tell what the creator gets')
        world.post(self.stranger, 'sync_balance')
        check(note in world.page(self.stranger, 'send_funds'), 'the send page does not tell what the creator gets')
        check('Its creator earns' in world.page(self.stranger, 'explorer_asset_detail', ['EARNER']), 'the asset page does not tell it')

        self.swap_with_toll(creator)

    def swap_with_toll(self, creator):
        """An item with a toll is offered, waits at the address of the offer, and goes to whoever takes it."""
        import json

        from API.channel_console_lib import DEFAULT_ALLOWED_STAGES
        from API.models import MessageChannelPolicy
        from API.unified_workflow_policy import UNIFIED_WORKFLOW_CHANNEL_KEY, UNIFIED_WORKFLOW_POLICY_VERSION
        from DeFi.models import SwapOffer
        from Listings.metadata import build_unique_metadata_payload
        from Chain.chain import AtomicTransaction, user_party
        world, node, item = self.world, self.node, 'TOLLCOIN#OFFERED'
        payload, _version = build_unique_metadata_payload(
            root_name='TOLLCOIN', asset_tag='OFFERED', name='Offered', description='An item', image='ipfs://QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG',
        )
        cid = world.ipfs.upload(json.dumps(payload).encode()).cid
        owner = user_party(self.owner.user)
        build = AtomicTransaction(owner)
        build.issue_asset('unique', item, self.friend.address, owner=owner, toll='0.5', toll_address=creator, metadata_cid=cid)
        self.send(self.owner, build)
        world.issue('messaging_channel', 'TOLLCOIN~SWAPS', ipfs_hash=world.ipfs.upload(b'{}').cid)
        MessageChannelPolicy.objects.create(
            channel_key=UNIFIED_WORKFLOW_CHANNEL_KEY, channel_name='TOLLCOIN~SWAPS', network_mode=MODE,
            version=UNIFIED_WORKFLOW_POLICY_VERSION, status='active', owner_account=self.owner.user, manager_account=self.owner.user,
            allowed_stages=list(DEFAULT_ALLOWED_STAGES), chain_metadata_status=MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED,
        )
        before, had = node.evr(creator), node.evr(self.friend.address)
        shown = world.post(self.friend, 'create_listing', {'price': '25', 'token_offered': item, 'preferred_token': 'EVR'})
        offer = SwapOffer.objects.filter(offer_token=item).first()
        check(offer, f'the offer was not made: {shown}')
        world.mine()
        check(node.asset(offer.hold.vault.address, item) == 1, 'the site does not hold the item')
        check(node.evr(creator) - before == Decimal('0.5'), 'the creator was not paid when the item was offered')
        check('gets 0.5 EVR for each one' in world.page(self.stranger, 'accept_swap_offer', [offer.pk]), 'the offer does not tell what the creator gets')
        shown = world.accept(offer)
        world.mine()
        check(node.asset(self.stranger.address, item) == 1, f'the item did not arrive: {shown}')
        check(node.evr(creator) - before == 1, f'the creator got {node.evr(creator) - before} in all')
        check(node.evr(self.friend.address) - had > 23, 'the seller was not paid')


def node_address(node):
    return node.rpc('getnewaddress')
