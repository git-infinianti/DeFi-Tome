"""EVR for new accounts: signing up, the pool running dry, and taking back what is left."""
from decimal import Decimal
from types import SimpleNamespace

from django.test import Client

from e2e_regtest import MODE, check


def join(world, name):
    """Sign up, confirm the email address and make a wallet, all through the pages. Returns the new address."""
    from django.contrib.auth.models import User
    from django.urls import reverse
    from Wallet.models import WalletAddress
    visitor = Client()
    visitor.post(reverse('register'), {
        'username': name, 'email': f'{name}@gmail.com', 'password': 'e2e-only-pw', 'confirm_password': 'e2e-only-pw',
    })
    user = User.objects.get(username=name)
    visitor.get(reverse('verify_email', args=[user.email_verification.verification_token]))
    visitor.post(reverse('portfolio'), {'wallet_name': name})
    return WalletAddress.objects.get(wallet__user=user, network_mode=MODE).address


def run(world):
    from django.core.cache import cache
    from django.core.management import call_command
    from Lucky import deposits
    from Lucky.models import House
    from Practice.models import ChainAction
    from Settings.networks import set_site_network
    from Tome.rpc_client import using_network_mode
    from Wallet.wallet import Wallet
    from Welcome import gifts, recovery_words
    from django.contrib.auth.models import User
    from hdwallet.entropies import BIP39Entropy

    node = world.node
    world.operator.user.is_superuser = True
    world.operator.user.save()
    set_site_network(MODE)
    with using_network_mode(MODE):
        pool = gifts.ready_pool()
        address = pool.vault.address
        check(pool.is_on == (MODE == 'testnet'), f'the pool on {MODE} is on: {pool.is_on}')
        world.post(world.operator, 'welcome_pool', {'step': 'terms', 'is_on': 'on', 'amount': '10', 'a_day': '100'}, expect='Saved')

        # Nothing in the pool yet, so the first two wait. Filling it pays them in the same block.
        early = [join(world, f'early{number}') for number in range(2)]
        world.mine()
        check([node.evr(one) for one in early] == [0, 0], 'someone was paid out of an empty pool')
        world.post(world.operator, 'welcome_pool', {'step': 'fill', 'amount': '35'}, expect='on its way')
        world.confirm('welcome_gift')
        check([node.evr(one) for one in early] == [10, 10], 'the first two did not get exactly 10')
        fee = 15 - node.evr(address)
        check(0 < fee < Decimal('0.05'), f'the pool paid a fee of {fee}')

        # Paid while signing up. The next one has to wait, because less than 10 is left.
        third, fourth = join(world, 'third'), join(world, 'fourth')
        world.confirm('welcome_gift')
        check((node.evr(third), node.evr(fourth)) == (10, 0), 'the third should be paid, and the fourth wait')

        # 30 more get in line. Then someone sends EVR from outside, and the job pays all, in two transactions.
        many = [join(world, f'many{number}') for number in range(30)]
        world.send_evr(world.operator, SimpleNamespace(address=address), Decimal('400'))
        world.mine()
        payments = ChainAction.objects.filter(kind='welcome_gift').count()
        call_command('pay_welcome_gifts', network=MODE, verbosity=0)
        world.confirm('welcome_gift')
        check(ChainAction.objects.filter(kind='welcome_gift').count() == payments + 2, 'the job did not send two payments')
        check(node.evr(fourth) == 10 and all(node.evr(one) == 10 for one in many), 'not everyone got exactly 10')
        call_command('pay_welcome_gifts', network=MODE)
        world.mine()
        check(node.evr(third) == 10, 'someone was paid twice')

        # The gift and EVR from someone else here leave the recovery words locked. A miner's own address opens them.
        early0 = User.objects.get(username='early0')
        check(recovery_words.look(early0) == (True, 0), 'the gift opened the recovery words')
        world.send_evr(world.operator, SimpleNamespace(address=early[0]), Decimal('5'))
        world.mine()
        check(recovery_words.look(early0) == (True, 0), 'EVR from someone here opened the recovery words')
        outside = Wallet(BIP39Entropy.generate(128), network_mode=MODE)
        stranger = SimpleNamespace(address=outside.get_address(), wif=outside.get_wif())
        world.send_evr(world.operator, stranger, Decimal('5'))
        world.mine()
        world.send_evr(stranger, SimpleNamespace(address=early[0]), Decimal('0.6'))
        world.mine()
        check(recovery_words.look(early0) == (True, Decimal('0.6')), f'0.6 from outside: {recovery_words.look(early0)}')
        world.send_evr(stranger, SimpleNamespace(address=early[0]), Decimal('0.4'))
        world.mine()
        check(recovery_words.look(early0)[0] is False, '1 EVR from outside did not open the recovery words')

        # The daily wheel of the casino counts the same payments, and wants 100 EVR.
        casino = House(network_mode=MODE)
        check('received 1 ' in deposits.why_not(casino, early0), f'after 1 EVR: {deposits.why_not(casino, early0)}')
        world.send_evr(world.operator, SimpleNamespace(address=early[0]), Decimal('200'))
        world.send_evr(world.operator, stranger, Decimal('100'))
        world.mine()
        world.send_evr(stranger, SimpleNamespace(address=early[0]), Decimal('99'))
        cache.clear()
        check('received 1 ' in deposits.why_not(casino, early0), 'EVR from someone here, or not in a block yet, counted for the wheel')
        world.mine()
        cache.clear()
        check(deposits.why_not(casino, early0) == '', '100 EVR from outside were not enough for the wheel')

        left, before = node.evr(address), node.evr(world.operator.address)
        world.post(world.operator, 'welcome_pool', {'step': 'take_back'}, expect='on its way')
        world.confirm('welcome_take_back')
        check(node.evr(address) == 0, 'something stayed in the pool')
        gained = node.evr(world.operator.address) - before
        check(left - Decimal('0.05') < gained < left, f'{left} left the pool and {gained} arrived')
    return f'fee for two people {fee} EVR'
