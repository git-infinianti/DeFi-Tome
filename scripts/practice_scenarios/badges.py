"""Badges, members-only coins, freezing, news channels and creator earnings, read back from the node."""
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
        from Practice.actions import perform
        action = perform(account.user, kind, 'badges', build)
        self.world.mine()
        check(self.node.confirmations(action.txid) == 1, f'{action.txid} is not in a block')
        return action

    def refused(self, account, build, reason):
        from Practice.actions import perform
        from Practice.chain import PracticeError
        try:
            perform(account.user, 'test', 'badges', build())
        except PracticeError as exc:
            check(reason in str(exc), f'refused with "{exc}", expected "{reason}"')
        else:
            check(False, f'the network accepted this, expected "{reason}"')

    def use_everything(self):
        self.transactions()
        return 'badges, rules, freezing' + (', creator earnings' if self.world.has_tolls else '')

    def transactions(self):
        """What AtomicTransaction can do, one by one."""
        from Practice.chain import AtomicTransaction, user_party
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

        if self.world.has_tolls:
            self.earnings(owner, build)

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


def node_address(node):
    return node.rpc('getnewaddress')
