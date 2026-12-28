"""The Evrmore lock: funded, found, collected with the secret, or taken back after the timelock."""
import hashlib
import secrets
from decimal import Decimal

from e2e_regtest import ROOT, check

BUNDLE = Decimal(1)


def run(world):
    from Tome.rpc_client import using_network_mode

    item = world.seller_unique('LOCK')
    # The site's visitors may have the main network selected. The lock must not care.
    with using_network_mode('mainnet'):
        for asset, quantity in (('APPLES', 25), (item, 1), (f'{ROOT}/PART', 3)):
            Trade(world, asset, quantity).take_back()
            Trade(world, asset, quantity).collect()
    return 'a divisible coin, a one-of-a-kind item and a sub-asset, each taken back and collected'


def refused(action, *args):
    from Lightning.errors import LightningError
    from Wallet.rpc import TransactionRejected
    try:
        action(*args)
    except (LightningError, TransactionRejected) as exc:
        return str(exc)
    return ''


class Trade:
    """One lock between the world's seller and buyer, funded and in a block."""

    def __init__(self, world, asset, quantity):
        from Lightning import chain
        self.world, self.asset, self.quantity = world, asset, quantity
        self.preimage = secrets.token_hex(32)
        self.lock_key, buyer = chain.new_key()
        self.refund_key, refund = chain.new_key()
        self.timelock = chain.height() + 20
        payment_hash = hashlib.sha256(bytes.fromhex(self.preimage)).hexdigest()
        self.script = chain.lock_script(payment_hash, buyer, refund, self.timelock)
        self.address = chain.lock_address(self.script)
        check(world.node.rpc('decodescript', self.script.hex())['p2sh'] == self.address, 'the node has another address')
        chain.asset_units(asset)

        check(self.find() is None, 'an empty lock looks funded')
        built = chain.build_funding(world.seller.user, self.address, asset, quantity, BUNDLE)
        self.txid = chain.submit(built['signed'])
        check(self.txid == built['txid'], 'the funding has another txid')
        found = self.find()
        check(found and (found.txid, found.confirmations) == (self.txid, 0), 'the funding was not found at once')
        check(chain.find_spend(found) is None, 'an unconfirmed funding looks spent')
        world.mine()
        self.funding = self.find()
        check(self.funding.confirmations == 1 and self.funding.evr_sats == 100_000_000, 'the funding was not confirmed')
        check(self.find(quantity + 1) is None and self.find(evr=2) is None, 'a wrong amount was accepted')
        check(chain.find_spend(self.funding) is None, 'the lock looks opened')
        check(chain.submit(built['signed']) == self.txid, 'sending the funding twice failed')

    def find(self, quantity=None, evr=BUNDLE):
        from Lightning import chain
        return chain.find_funding(self.address, self.asset, quantity or self.quantity, evr)

    def refund(self):
        from Lightning import chain
        return chain.build_refund(self.funding, self.asset, self.quantity, self.script, self.refund_key,
                                  self.timelock, self.world.seller.address)

    def finish(self, built, account, preimage):
        """Send the transaction that opens the lock and check where everything went."""
        from Lightning import chain
        node = self.world.node
        assets, evr = node.asset(account.address, self.asset), node.evr(account.address)
        check(chain.submit(built['signed']) == built['txid'], 'the lock was opened by another txid')
        for confirmed in (0, 1):
            spend = chain.find_spend(self.funding)
            check((spend.txid, spend.confirmations) == (built['txid'], confirmed), 'the spend was not found')
            check(spend.preimage_hex == preimage, 'the wrong preimage was read')
            if not confirmed:
                self.world.mine()
        check(node.asset(account.address, self.asset) - assets == self.quantity, 'the asset did not arrive')
        fee = 1 - (node.evr(account.address) - evr)
        check(0 < fee < Decimal('0.05'), f'the fee was {fee} EVR')
        check(self.find().txid == self.txid, 'an opened lock can no longer be found')

    def collect(self):
        from Lightning import chain
        built = chain.build_collect(self.funding, self.asset, self.quantity, self.script, self.lock_key,
                                    self.preimage, self.world.buyer.address)
        self.finish(built, self.world.buyer, self.preimage)
        check(refused(chain.submit, self.refund()['signed']), 'a collected lock was taken back')

    def take_back(self):
        from Lightning import chain
        built = self.refund()
        while chain.height() < self.timelock:
            check('non-final' in refused(chain.submit, built['signed']), 'the node allowed an early refund')
            self.world.mine()
        self.finish(built, self.world.seller, None)
