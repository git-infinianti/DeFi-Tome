"""A player of one copy of the site at a casino of another, each with its own process, database and key.

This one runs the casino. The other one, second_site.py, has the player with their wallet. Notes go over a relay of the
test, and pages the way a browser would carry them. What was paid is read from the node.
"""
from contextlib import ExitStack
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from e2e_regtest import MODE, SecondSite, check

from .casino import Casinos

HOST = 'https://casino.example'


def run(world):
    from django.conf import settings
    from Tome.rpc_client import using_network_mode

    from lightning_scenarios.relay import Relay
    world.set_up_practice()
    relay = Relay()
    with ExitStack() as after, using_network_mode(MODE):
        after.callback(relay.server_close)
        after.callback(relay.shutdown)
        after.enter_context(patch.object(settings, 'EVRLIGHT_RELAYS', [relay.url]))
        after.enter_context(patch.object(settings, 'PUBLIC_SITE_URL', HOST, create=True))
        other = SecondSite(world.node, relay, world.node.datadir / 'player-site')
        after.callback(other.stop)
        casino = play_there(world, other, relay)
        return f'{casino}. Quibloom: {keep_a_quib_there(world, other, relay)}'


def play_there(world, other, relay):
    from django.core.cache import cache
    from django.test import Client
    from django.urls import reverse

    from Casino.limits import confirm_adult
    from DeFi import shared_swaps
    from Lucky import bank, options
    from Lucky.models import Bill, Guest, Transfer
    from Practice.models import ChainAction

    node, all_ = world.node, Casinos(world)
    world.send_evr(world.operator, SimpleNamespace(address=other.address), Decimal(100))
    world.mine()
    values = {**options.to_json(options.defaults()), 'chip_price': '0.01'}
    house = bank.create_house(world.operator.user, title='Faraway', source='new', new_name='FARCHIP', options=values)
    all_.block()
    house.refresh_from_db()
    chip = house.coin

    def work():
        cache.clear()
        shared_swaps.exchange()
    work()
    [seen] = other.ask('casinos')
    check(seen == ['Faraway', HOST, chip], f'the other site shows {seen}')

    # In, with a pass that the wallet there signed.
    browser = Client()
    pass_ = other.ask('casino_pass')
    page = browser.post(reverse('lucky_guest', args=[house.pk]), {'pass': pass_})
    check('Play here as a guest?' in page.content.decode(), 'the pass was refused')
    check(browser.post(reverse('lucky_guest_in', args=[house.pk]), {'pass': pass_}).status_code == 302, 'the guest was not let in')
    guest = Guest.objects.get()
    check(guest.address == other.address, f'the guest is {guest.address}')
    confirm_adult(guest.user)
    player = SimpleNamespace(user=guest.user, address=guest.address)

    def pay(name, **data):
        """Ask for chips here, pay there and come back. Returns the transaction and its network fee."""
        there = browser.post(reverse(name, args=[house.pk]), data).headers['Location']
        check('/arcade/elsewhere/pay/' in there, f'{name} led to {there}')
        back = other.ask('casino_pay', parse_qs(urlsplit(there).query)['bill'][0])
        check(back.startswith(f'{HOST}/arcade/lucky/guest/paid/'), f'the player came back to {back}')
        back = back.removeprefix(HOST)
        check(browser.get(back).status_code == 302, 'the payment was not found')
        txid = parse_qs(urlsplit(back).query)['txid'][0]
        check(ChainAction.objects.get(txid=txid).kind == 'lucky_guest', 'the payment was not counted')
        all_.block()
        browser.get(back)
        check(Transfer.objects.filter(action__txid=txid).count() == 1, 'a payment counted twice')
        return txid

    evr, admin = node.evr(other.address), node.evr(world.operator.address)
    pay('lucky_buy', amount='1000')
    fee = evr - node.evr(other.address) - Decimal('10.1')
    check(0 < fee < Decimal('0.1'), f'the player paid {fee} EVR in fees for buying')
    check(all_.chips(house, player) == 1000, f'the guest has {all_.chips(house, player)} chips')
    house.refresh_from_db()
    check(house.till_sats == 8 * 10 ** 8, f'the jackpot has {house.till_sats}')
    check(node.evr(world.operator.address) - admin > 0, 'the admins got nothing')

    # Play, and take everything home. The till pays the network, and the guest pays the till.
    for _ in range(5):
        all_.play(house, player, 'wheel', 10, 'calm')
    chips, evr, purse = all_.chips(house, player), node.evr(other.address), all_.purse(house, player, 'EVR')
    browser.post(reverse('lucky_cash_out', args=[house.pk]), {'coin': chip})
    out = Transfer.objects.filter(kind='cash_out').latest('pk')
    all_.block()
    check(node.asset(other.address, chip) == chips and node.evr(other.address) == evr, 'the chips did not arrive, or cost EVR of the wallet')
    out_fee = purse - all_.purse(house, player, 'EVR')
    check(out_fee == out.action.fee_evr > 0, f'the guest paid {out_fee} for a fee of {out.action.fee_evr}')

    # Back in with some of them, and out again with all, also with what was set aside.
    pay('lucky_bring', amount='100')
    check(all_.chips(house, player) == 100 and node.asset(other.address, chip) == chips - 100, 'bringing chips went wrong')
    evr, purse = node.evr(other.address), all_.purse(house, player, 'EVR')
    browser.post(reverse('lucky_cash_out', args=[house.pk]), {'coin': 'EVR'})
    all_.block()
    got = node.evr(other.address) - evr
    fee_out = Transfer.objects.filter(kind='cash_out').latest('pk').action.fee_evr
    left = all_.purse(house, player, 'EVR')
    check(got > 0 and got + fee_out + left == purse, f'{got} came of {purse}, with a fee of {fee_out} and {left} left')
    pay('lucky_guest_fees')
    browser.post(reverse('lucky_cash_out', args=[house.pk]), {'coin': chip, 'amount': '50'})
    all_.block()
    check(node.asset(other.address, chip) == chips - 50, 'the last chips did not arrive')

    # A payment that the network says nothing about is not counted, and a second one for the same bill neither.
    check(not Bill.objects.filter(transfer=None).exists(), 'a bill is still open')
    check(world.operator.wif not in str(relay.events) and house.pot.wif not in str(relay.events), 'the relay saw a key')
    bank.set_paused(house, True)
    return f'fees in EVR: buy {fee}, move chips out {out_fee}, move EVR out {fee_out}; {all_.blocks} blocks'


def keep_a_quib_there(world, other, relay):
    """The same player gets a quib in a game of the first site, from the wallet on the other one, and takes it all home."""
    from django.core.cache import cache
    from django.test import Client
    from django.urls import reverse

    from DeFi import shared_swaps
    from Lucky.models import Guest
    from Quibloom import coin, game, options
    from Practice.chain import to_sats
    from Quibloom.models import Keeper, ProofEntry, Quib

    node = world.node
    garden = coin.create_garden(
        world.operator.user, title='Faraway Garden', coin_choice='new', new_name='FARSPARK',
        options=options.to_json(options.defaults()),
    )
    world.confirm('quibloom_open')
    coin.refresh_garden(garden)
    cache.clear()
    shared_swaps.exchange()
    check('Faraway Garden' in other.ask('games'), 'the other site does not show the game')

    browser, play = Client(), reverse('quibloom', args=[garden.pk])
    pass_ = other.ask('game_pass', 'Faraway Garden')
    check('Play here as a guest?' in browser.post(reverse('arcade_guest'), {'pass': pass_}).content.decode(), 'the pass was refused')
    check(browser.post(reverse('arcade_guest_in'), {'pass': pass_}).headers['Location'] == play, 'the guest was not let in')
    user = Guest.objects.get(address=other.address).user
    here = user.user_wallet.addresses.get().address
    check(here != other.address, 'the guest wallet has the address of the other wallet')
    page = browser.get(play).content.decode()
    check('You play here as a guest from' in page and 'Get a quib' in page, 'the game does not open')

    def bring(name, amount):
        there = browser.post(reverse('arcade_guest_ask'), {'coin': name, 'amount': amount}).headers['Location']
        check('/arcade/elsewhere/fill/' in there, f'asking for {name} led to {there}')
        back = other.ask('fill', parse_qs(urlsplit(there).query)['letter'][0])
        check(back.startswith(f'{HOST}/arcade/guest/filled/'), f'the player came back to {back}')
        browser.get(back.removeprefix(HOST))
        world.mine()

    def home(name):
        browser.post(reverse('arcade_guest_home'), {'coin': name})
        world.confirm('guest_home')

    start = node.evr(other.address)
    bring('EVR', '10')
    check(node.evr(here) == 10, f'the guest wallet has {node.evr(here)} EVR')
    browser.post(reverse('quibloom_new', args=[garden.pk]), {'agree': '1', 'word': 'far away'})
    world.confirm('quibloom_adopt')
    quib = Quib.objects.get(garden=garden)
    check(quib.status == 'playing' and quib.keeper.user == user, f'the quib is {quib.status}')
    game.act(garden, user, 'hatch', {'utc_offset': 0})
    state = browser.get(reverse('quibloom_state', args=[garden.pk])).json()
    check(state['ok'] and state['state']['pet']['stage'] == 1, f'the game says {state}')
    # Upkeep costs the coin of the game too, which a guest has only from playing.
    keeper = game.keeper_for(garden, user)
    ProofEntry.objects.create(keeper=keeper, kind='round', amount_sats=to_sats(10), data={})
    Keeper.objects.filter(pk=keeper.pk).update(earned_sats=to_sats(10))
    coin.collect(garden, user)
    world.confirm('quibloom_collect')
    browser.post(reverse('quibloom_upkeep', args=[garden.pk]), {'from': 'wallet', 'period': 'day', 'count': '1'})
    world.confirm('quibloom_upkeep')

    # Out of the game, home, back again, and home with everything.
    def take_out():
        browser.post(reverse('quibloom_take_out', args=[garden.pk]))
        world.confirm('quibloom_take_out')
        home(quib.asset)
        check(node.asset(other.address, quib.asset) == 1, 'the quib did not come home')
    take_out()
    check(quib.asset in browser.get(reverse('arcade_guest_wallet')).content.decode(), 'the quib at home is not offered')
    bring(quib.asset, '1')
    browser.post(reverse('quibloom_bring_in', args=[garden.pk]), {'asset': quib.asset})
    world.confirm('quibloom_bring_in')
    quib.refresh_from_db()
    check(quib.status == 'playing', f'the quib that came back is {quib.status}')
    take_out()
    home('EVR')
    check(node.evr(here) == 0, f'{node.evr(here)} EVR stayed in the guest wallet')
    check(user.user_wallet.addresses.get().wif not in str(relay.events), 'the relay saw a key')
    coin.set_paused(garden, True)
    return f'a quib and all it took cost {start - node.evr(other.address)} EVR'
