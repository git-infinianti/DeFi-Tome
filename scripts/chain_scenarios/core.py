"""The shared part: setup, and atomic transactions with every kind of output."""
from decimal import Decimal

from e2e_regtest import MODE, check


def run(world):
    from Chain.actions import perform
    from Chain.chain import AtomicTransaction, ChainError, balance, user_party, vault_party
    from Tome.rpc_client import using_network_mode
    from Chain.issuer import new_name, new_vault, publish_metadata, treasury_party

    node = world.node
    issuer = world.set_up_house()
    root = issuer.root_name
    check(node.asset(issuer.treasury.address, f'{root}!') == 1, 'the owner token is not in the treasury')
    cid = node.rpc('getassetdata', root)['ipfs_hash']
    check(world.ipfs.json(cid)['symbol'] == root, 'the metadata does not name the asset')

    with using_network_mode(MODE):
        vault = new_vault()
        seller, pot = user_party(world.seller.user), vault_party(vault)

        # A whole supply that needs more digits than a JSON number can hold.
        shares = new_name(issuer, '/POOL_{}')
        build = AtomicTransaction(seller)
        build.issue_asset('sub', shares, vault.address, quantity=10_000_000, units=8, owner=treasury_party(issuer))
        perform(world.seller.user, 'test', 'issue shares', build)
        world.confirm('test')
        check(node.asset(vault.address, shares) == 10_000_000, 'the supply is not in the vault')

        # Three transfers, a new one-of-a-kind ticket and a message, all or nothing.
        ticket = new_name(issuer, '#LOAN-{}')
        terms = publish_metadata(ticket, name='Ticket', description='Test', type='Loan', kind='unique', use='A test loan ticket.', terms={'principal': '5'})
        before = node.evr(world.seller.address)
        build = AtomicTransaction(seller)
        build.move(seller, vault.address, 'APPLES', Decimal('12.34'), message=terms)
        build.move(seller, vault.address, 'EVR', Decimal('50'))
        build.move(pot, world.seller.address, shares, Decimal('0.00000001'))
        build.issue_asset('unique', ticket, world.seller.address, metadata_cid=terms, owner=treasury_party(issuer))
        action = perform(world.seller.user, 'test', 'everything at once', build)
        check(balance(vault.address, 'EVR') == 50, 'coins sent since the last block are not counted')

        # Spends the vault's unconfirmed coins, in the same block.
        build = AtomicTransaction(seller)
        build.move(pot, world.seller.address, 'EVR', Decimal('20'))
        build.move(seller, vault.address, 'APPLES', Decimal('1'))
        second = perform(world.seller.user, 'test', 'same block', build)
        world.confirm('test')

    check(node.confirmations(action.txid) == 1, 'the first transaction did not confirm')
    check(node.asset(world.seller.address, ticket) == 1, 'the ticket did not arrive')
    check(node.asset(world.seller.address, shares) == Decimal('0.00000001'), 'the share did not arrive')
    check(node.asset(vault.address, shares) == Decimal('9999999.99999999'), 'the share change is wrong')
    check(node.asset(vault.address, 'APPLES') == Decimal('13.34'), 'the coins did not arrive')
    check(node.evr(vault.address) == 30, 'the vault EVR is wrong')
    spent = before - node.evr(world.seller.address)
    check(spent == 35 + action.fee_evr + second.fee_evr, f'the seller spent {spent} EVR')
    check(node.asset(issuer.treasury.address, f'{root}!') == 1, 'the owner token was lost')

    with using_network_mode(MODE):
        build = AtomicTransaction(seller)
        build.move(pot, world.seller.address, 'EVR', Decimal('31'))
        try:
            perform(world.seller.user, 'test', 'too much', build)
        except ChainError as exc:
            check('not enough EVR' in str(exc), f'unexpected refusal: {exc}')
        else:
            check(False, 'the vault paid out more than it has')

        # Two transactions priced on the same vault balance: only one can happen.
        first, late = (AtomicTransaction(user_party(account.user)) for account in (world.seller, world.buyer))
        for build, account in ((first, world.seller), (late, world.buyer)):
            build.move(pot, account.address, 'EVR', Decimal('10'))
        signed = late.build()
        perform(world.seller.user, 'test', 'first', first)
        late.build = lambda: signed
        try:
            perform(world.buyer.user, 'test', 'late', late)
        except ChainError as exc:
            check('just ahead of you' in str(exc), f'unexpected refusal: {exc}')
        else:
            check(False, 'both transactions were accepted')
    world.mine()
    check(node.evr(vault.address) == 20, 'the vault paid twice')
    page = world.page(world.seller, 'transactions')
    check('everything at once' in page, 'the history does not show the action')
    return f'fees {action.fee_evr} and {second.fee_evr} EVR'
