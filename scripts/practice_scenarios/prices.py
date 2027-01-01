"""Price sources and reports, sent and recognized as Evrmore channel messages."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from e2e_regtest import MODE, check


def allow_reporting(user):
    """The permissions a site admin gives someone who may report prices."""
    from django.contrib.auth.models import Permission
    user.user_permissions.add(*Permission.objects.filter(codename__in=(
        'add_pricefeeddata', 'change_pricefeedsource', 'add_pricereport', 'change_pricesource',
    )))


def second_address(account):
    """Another address of the same wallet."""
    from types import SimpleNamespace
    from Wallet.models import WalletAddress
    from Wallet.wallet import Wallet
    stored = account.user.user_wallet
    keys = Wallet(stored.entropy, stored.passphrase, network_mode=MODE)
    # Far away from the addresses that the site hands out.
    index = 500
    record = WalletAddress.objects.create(
        wallet=stored, network_mode=MODE, address=keys.get_address(index), wif=keys.get_wif(index),
        account=0, index=index, is_change=False,
    )
    return SimpleNamespace(user=account.user, address=record.address, wif=record.wif)


def run(world):
    from django.core.cache import cache
    from django.urls import reverse
    from django.utils import timezone
    from Practice.chain import PracticeError
    from Tome.rpc_client import using_network_mode
    from Practice.models import ChainAction
    from Frontier.house.models import PriceReport, PriceSource
    from Frontier.house.prices import trusted_price
    from Wallet.rpc import TransactionRejected

    node, coin = world.node, 'APPLES'
    root = world.set_up_practice().root_name
    PriceSource.objects.update(is_active=False)

    def report(account, price, expect='Reported', accept=True):
        data = {'coin': coin, 'price': price}
        if accept:
            data['accept_unusual'] = f'{coin} {price}'
        world.post(account, 'submit_price', data, expect=expect)
        return PriceReport.objects.first()

    def price_now():
        with using_network_mode(MODE):
            return trusted_price(coin)

    def no_price(why):
        try:
            price_now()
        except PracticeError as exc:
            check('Nobody has reported' in str(exc), f'unexpected refusal: {exc}')
        else:
            check(False, why)

    # Someone without permission can read, but not register or report.
    world.post(world.buyer, 'manage_oracle', {'action': 'register', 'name': 'Buyer'}, expect='Only site staff')
    world.post(world.buyer, 'submit_price', {'coin': coin, 'price': '1'}, expect='Only site staff')
    check(not PriceSource.objects.filter(reporter=world.buyer.user).exists(), 'an ordinary person got a source')

    # Two people register in the same block. Each pays 100 EVR and the network fee.
    allow_reporting(world.seller.user)
    sources = {}
    before = node.evr(world.seller.address)
    for account, name in ((world.operator, 'Desk one'), (world.seller, 'Desk two')):
        world.post(account, 'manage_oracle', {'action': 'register', 'name': name}, expect='Registered')
        sources[name] = PriceSource.objects.get(name=name)
    fee = sources['Desk two'].open_action.fee_evr
    world.post(world.seller, 'submit_price', {'coin': coin, 'price': '2'}, expect='not in a block yet')
    world.confirm('price_source')
    check(before - node.evr(world.seller.address) == 100 + fee, 'registering did not cost 100 EVR and the fee')
    one, two = sources['Desk one'], sources['Desk two']
    for account, source in ((world.operator, one), (world.seller, two)):
        check(node.asset(account.address, source.channel_asset) == 1, f'{source} is not with its reporter')
        data = node.rpc('getassetdata', source.channel_asset)
        check(data['ipfs_hash'] == source.metadata_cid, 'the channel does not carry its details')
        check(world.ipfs.json(source.metadata_cid)['practice']['source'] == source.name, 'the details are wrong')
    check(one.channel_asset.startswith(f'{root}~PRC_'), 'the channel has another name')
    world.post(world.seller, 'manage_oracle', {'action': 'register', 'name': 'Third'}, expect='only have one')

    # The channel must also come back when the wallet keeps it at another address.
    elsewhere = second_address(world.seller)
    world.send_asset(world.seller, elsewhere, two.channel_asset, 1)
    world.mine()

    no_price('there is a price before anyone reported')
    world.post(world.operator, 'submit_price', {'coin': 'EVR', 'price': '2'}, expect='always costs 1')
    world.post(world.operator, 'submit_price', {'coin': 'NOSUCHCOIN', 'price': '2'}, expect='does not exist')
    world.post(world.operator, 'submit_price', {'coin': coin, 'price': '0'}, expect='more than zero')

    # A typing mistake is caught, and can be confirmed. Then a correction, all in one block.
    reports = [report(world.operator, '2.5')]
    count = ChainAction.objects.count()
    page = world.client(world.operator).post(reverse('submit_price'), {'coin': coin, 'price': '25'})
    check('Is this price right?' in page.content.decode(), 'an unusual price was not questioned')
    check(ChainAction.objects.count() == count, 'an unusual price was sent without asking')
    reports.append(report(world.operator, '25'))
    reports.append(report(world.operator, '2.40000001'))
    before = node.evr(world.seller.address)
    reports.append(report(world.seller, '2.7'))
    check(price_now() == Decimal('2.550000005'), f'the median is {price_now()}')
    world.confirm('price_report')
    check(before - node.evr(world.seller.address) == reports[-1].action.fee_evr, 'reporting cost more than the fee')
    check(node.asset(world.operator.address, one.channel_asset) == 1, 'the first channel was lost')
    check(node.asset(elsewhere.address, two.channel_asset) == 1, 'the second channel left its address')

    log = (node.datadir / 'regtest' / 'debug.log').read_text(errors='replace').splitlines()
    for item in reports:
        check(node.confirmations(item.action.txid) == 1, f'{item.action} is not in the block')
        # The node shortens transaction ids in its log.
        recognized = [line for line in log if 'Got message' in line and item.action.txid[:10] in line]
        check(recognized and item.source.channel_asset in recognized[0], 'the node did not recognize a report')
        file = world.ipfs.json(item.metadata_cid)
        check(file['symbol'] == item.source.channel_asset, 'the report does not name its channel')
        check(Decimal(file['practice']['price_evr']) == item.price_evr, 'the report has another price')

    # Anyone can compare a report with the network, and a changed database is noticed.
    def checked(item):
        cache.clear()
        return world.page(world.buyer, 'price_history', args=[coin], query={'check': item.pk})
    for item in reports:
        check('This report matches the network' in checked(item), 'a real report did not match')
    PriceReport.objects.filter(pk=reports[-1].pk).update(price_evr=Decimal('9'))
    check('does not match the network' in checked(reports[-1]), 'a changed price was not noticed')
    PriceReport.objects.filter(pk=reports[-1].pk).update(price_evr=reports[-1].price_evr)
    page = world.page(world.buyer, 'price_feeds')
    check('2.7 EVR' in page and '2.40000001 EVR' in page, 'the page does not show the lowest and highest price')

    # A report that the network refuses leaves nothing behind.
    count = PriceReport.objects.count()
    with patch('Practice.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        report(world.seller, '3', expect='did not accept this')
    check(world.latest_action('price_report').status == 'failed', 'the refused report is not marked as failed')
    check(PriceReport.objects.count() == count, 'the refused report was kept')
    check(price_now() == Decimal('2.550000005'), 'the refused report changed the price')
    check(node.asset(elsewhere.address, two.channel_asset) == 1, 'the channel was lost with the refused report')

    # A source that is off does not count, and neither does a report that ran out.
    world.post(world.operator, 'manage_oracle', {'action': 'turn_off', 'source': two.pk}, expect='no longer count')
    check(price_now() == Decimal('2.40000001'), 'a source that is off still counts')
    PriceReport.objects.filter(source=one).update(expires_at=timezone.now() - timedelta(seconds=1))
    no_price('a report that ran out still counts')
    world.post(world.operator, 'manage_oracle', {'action': 'turn_on', 'source': two.pk}, expect='count again')
    check(price_now() == Decimal('2.7'), 'a source that is on again does not count')

    PriceSource.objects.update(is_active=False)
    return f'{len(reports)} reports in one block, {reports[-1].action.fee_evr} EVR each'
