"""The network itself refuses a transaction of the Counting House that someone changed.

The cases and expected refusals come from Evrmore's own raw transaction test,
test/functional/feature_rawassettransactions.py in https://github.com/EvrmoreOrg/Evrmore
Copyright (c) 2014-2016 The Bitcoin Core developers
Copyright (c) 2017-2020 The Raven Core developers
Distributed under the MIT software license.

There one wallet signs everything. Here the site and a visitor sign one transaction together.
"""
from decimal import Decimal

from e2e_regtest import BURN_ADDRESS, MODE, check

TRANSFER = '65767274'  # evrt
ISSUE_UNIQUE_COST = 5 * 10 ** 8


def run(world):
    from Chain.actions import perform
    from Chain.chain import AtomicTransaction, to_sats, user_party, vault_party
    from Tome.rpc_client import using_network_mode
    from Chain.issuer import new_name, new_vault, treasury_party
    from Wallet.rpc import sign_raw_transaction

    node, seller = world.node, world.seller
    issuer = world.set_up_house()
    refused = []

    def refuses(signed, reason):
        """Both ways of offering a transaction to the network must turn it down."""
        answer = node.rpc('testmempoolaccept', [signed])[0]
        check(not answer['allowed'], f'the network would accept this, expected: {reason}')
        try:
            node.rpc('sendrawtransaction', signed)
        except RuntimeError as exc:
            check(reason in str(exc), f'refused with {exc}, expected: {reason}')
        else:
            check(False, f'the network accepted this, expected: {reason}')
        refused.append(reason)

    class Changed(AtomicTransaction):
        """A transaction of the Counting House whose outputs are changed before anyone signs."""

        change = staticmethod(lambda transfers: transfers)

        def _outputs(self, transfers):
            return super()._outputs(self.change(transfers))

        def _verify(self, raw, spent, transfers):
            """Not compared: this is about what the network does."""
            self.raw = raw

    def resized(coin, difference):
        """Change the first output of a coin by some satoshis."""
        def change(transfers):
            transfers = list(transfers)
            index = next(i for i, item in enumerate(transfers) if item[1] == coin)
            address, coin_name, sats, *rest = transfers[index]
            transfers[index] = (address, coin_name, sats + difference, *rest)
            return transfers
        return change

    with using_network_mode(MODE):
        person, vault = user_party(seller.user), new_vault()
        pot, treasury = vault_party(vault), treasury_party(issuer)
        fill = AtomicTransaction(person)
        fill.move(person, vault.address, 'TICKETS', 10)
        perform(seller.user, 'test', 'fill the vault', fill)
        world.confirm('test')

        def trade(kind=Changed):
            """The visitor pays 100 APPLES, and the vault gives 4 of its 10 TICKETS."""
            build = kind(person)
            build.move(person, vault.address, 'APPLES', 100)
            build.move(pot, person.change, 'TICKETS', 4)
            return build

        # Assets must add up, to the last unit.
        for difference in (-20, -2, -1, 1, 2, 20):
            build = trade()
            build.change = resized('APPLES', difference * 10 ** 6)
            refuses(build.build()['signed'], 'bad-tx-inputs-outputs-mismatch')
        # Whole coins stay whole.
        for difference in (-10_000_000, -1, 1, 10_000_000):
            build = trade()
            build.change = resized('TICKETS', difference)
            refuses(build.build()['signed'], 'bad-txns-transfer-asset-amount-not-match-units')

        # A certificate or ticket needs the right price, at the right address, and the owner token.
        def ticket(change):
            build = Changed(person)
            build.issue_asset('unique', new_name(issuer, '#LOAN-{}'), person.change, owner=treasury)
            build.change = change
            return build.build()['signed']

        def burned(address=None, difference=0):
            def change(transfers):
                return [
                    (address or item[0], item[1], item[2] + difference, *item[3:])
                    if item[1] == 'EVR' and item[2] == ISSUE_UNIQUE_COST else item
                    for item in transfers
                ]
            return change

        cost = 'bad-txns-issue-unique-asset-burn-outpoints-not-found'
        for change in (burned(difference=-10 ** 7), burned(BURN_ADDRESS)):
            refuses(ticket(change), cost)

        build = Changed(person)
        build.issue_asset('unique', new_name(issuer, '#LOAN-{}'), person.change, owner=treasury)
        build.moves.clear()
        refuses(build.build()['signed'], 'bad-tx')

        # Once both have signed, neither can change what the other agreed to.
        built = trade(AtomicTransaction).build()
        signed = built['signed']
        for sats, other in ((to_sats(4), to_sats(5)), (to_sats(6), to_sats(5))):
            before = _transfer('TICKETS', sats)
            check(signed.count(before) == 1, 'the transfer is not in the transaction')
            signed = signed.replace(before, _transfer('TICKETS', other))
        refuses(signed, 'mandatory-script-verify-flag-failed')

        # The site's signature alone does not take the visitor's coins.
        build = trade()
        build.build()
        half = node.rpc('signrawtransaction', build.raw, [], list(pot.keys.values()))
        check(not half['complete'], 'the site could sign for the visitor')
        try:
            sign_raw_transaction(build.raw, wif_keys=list(pot.keys.values()))
        except Exception:
            pass
        else:
            check(False, 'the site takes a transaction that is only partly signed')
        refuses(half['hex'], 'mandatory-script-verify-flag-failed')

        # And the untouched one goes through.
        perform(seller.user, 'test', 'an honest trade', trade(AtomicTransaction))
        world.confirm('test')
    check(node.asset(vault.address, 'TICKETS') == Decimal(6), 'the honest trade did not happen')
    return f'{len(refused)} changed transactions refused'


def _transfer(name, sats):
    """The start of a transfer output's script, as Evrmore writes it."""
    return f'{TRANSFER}{len(name):02x}{name.encode().hex()}{sats.to_bytes(8, "little").hex()}'
