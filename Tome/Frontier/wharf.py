"""The wharf: the only way between the Evrmore network and a town.

Coins and goods come in when their payment is in a block, once. They leave with a statement: a file with everything that the
player had, got and gave in the town since their last shipment. The site adds it up again before it sends anything, stores
it on IPFS, and the transfer carries its fingerprint. A quib goes to its vault, the same address as while it plays in
Quibloom, with a little EVR for the way back. The player pays every other network fee.
"""
from decimal import ROUND_UP, Decimal

from django.db.models import Q
from django.utils import timezone

from Lucky.guests import guest_of, require_here
from Media.asset_metadata import store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Practice.actions import perform, undo_for
from Practice.chain import (
    EVR, AtomicTransaction, Party, PracticeError, balance, call, parse_amount, to_amount, to_sats, user_addresses, user_party,
)
from Practice.issuer import holds
from Practice.models import ChainAction
from Quibloom import coin as quibloom, quibs, uptime
from Quibloom.models import Quib, QuibMove

from . import build as building, deeds, play, residents
from .models import COIN, UNITS, Account, Line, Passage, Resident, Settler, Shipment
from .network import on_its_network
from .open import require_open, require_ready
from .turn import plain, take_turn

VERSION = 1
SATS = 100_000_000
# EVR that comes along with a quib and pays for its way back to a wallet. What that doesn't use goes to its owner.
QUIB_RESERVE = quibs.BURN_RESERVE


# ---------- Who pays, and who gets it ----------

def _payer(user, coin=None, amount=0):
    """The wallet that pays the network fee, after a look at whether it has enough of a coin and any EVR.

    That of a guest from another copy is the one that this site keeps for them (Lucky/guest_wallet.py).
    """
    require_here(user)
    if coin:
        held = quibloom._spendable(user_addresses(user), coin)
        if held < amount:
            raise PracticeError(f'This takes {plain(to_sats(amount))} {quibloom.coin_title(coin)}, and you have {plain(to_sats(held))} in your wallet.')
    payer = user_party(user)
    quibloom._check_can_pay(payer)
    return payer


def _to_address(user):
    """Where what leaves the town goes. From a guest wallet it can only go on to the guest's own address."""
    require_here(user)
    return user_party(user).change


def home_of(user):
    """The address that what a player takes out of a guarded town goes to: their own, also that of a guest from another copy. '' without a wallet."""
    if guest := guest_of(user):
        return guest.address
    try:
        return user_party(user).change
    except PracticeError:
        return ''


def _pot(land):
    # Not a vault_party: that would spend the whole pot each time, so only one player at once could.
    return Party(keys={land.pot.address: land.pot.wif}, change=land.pot.address)


def _settler(land, user):
    settler = Settler.objects.filter(land=land, user=user).first()
    if settler is None:
        raise PracticeError('You have nothing in this town yet.')
    return settler


def _ware(land, unit):
    ware = land.wares.get(unit) if isinstance(unit, str) else None
    if ware is None:
        raise PracticeError('Choose the coin or one of the goods of this town.')
    return ware


# ---------- Into town ----------

@on_its_network
def bring(land, user, unit, amount):
    """Move coins or goods from a wallet into the town. They count once the payment is in a block. Returns the Shipment."""
    require_open(land)
    ware = _ware(land, unit)
    amount = parse_amount(amount, ware.asset)
    payer = _payer(user, ware.asset, amount)
    settler = play.settler_of(land, user)
    build = AtomicTransaction(payer)
    build.move(payer, land.pot.address, ware.asset, amount)

    def record(action):
        Shipment.objects.create(land=land, settler=settler, kind=Shipment.IN, unit=unit, sats=to_sats(amount), action=action)
    # When it never happens nothing was counted, so there is nothing to undo.
    action = perform(user, 'frontier_bring', f'Moved {plain(to_sats(amount))} {ware.asset} into {land.title}', build, record=record)
    return Shipment.objects.select_related('action').get(action=action)


def settle(land=None, user=None):
    """Count what came in or went out and is in a block. Each once, and safe to run at any time."""
    def waiting(model, place):
        found = model.objects.filter(settled_at=None, action__status=ChainAction.STATUS_CONFIRMED).select_related('action')
        if land is not None:
            found = found.filter(**{place: land})
        return found if user is None else found.filter(settler__user=user)
    shipments = list(waiting(Shipment, 'land').exclude(kind=Shipment.OUT).select_related('land', 'settler', 'action').order_by('id'))
    passages = list(waiting(Passage, 'resident__land').select_related('resident__land', 'settler', 'action').order_by('id'))
    if shipments or passages:
        uptime.ensure()
    for shipment in shipments:
        _settle(shipment)
    for passage in passages:
        _settle_passage(passage)


def _settle(shipment):
    data = {'shipment': shipment.pk, 'unit': shipment.unit, 'sats': shipment.sats, 'txid': shipment.action.txid}
    with take_turn(shipment.land, shipment.settler, deed=('come_in', data)) as turn:
        # Someone else may have settled it before the lock.
        if Shipment.objects.filter(pk=shipment.pk, settled_at=None).update(settled_at=timezone.now()):
            _come_in(turn, data)


@deeds.deed('come_in')
def _come_in(turn, data):
    """A payment to the pot is in a block. Without a settler it is a gift of the admins to the town."""
    unit = data['unit']
    turn.arrive(turn.me if turn.settler else 'chest' if unit == COIN else 'wild', unit, data['sats'])
    turn.note('shipment_in' if turn.settler else 'supplied', shipment=data['shipment'])


# ---------- To a wallet ----------

@on_its_network
def take(land, user, unit, amount=None):
    """Move coins or goods from the town to the player's wallet, all that a wallet can hold without an amount. Returns the Shipment."""
    require_ready(land)
    ware, settler = _ware(land, unit), _settler(land, user)
    typed = None if amount in (None, '') else parse_amount(amount, ware.asset)
    return quibloom._twice(lambda: _take(land, settler, user, ware, typed))


def most_out(sats, units):
    """The most that can leave, in what the coin can be divided into. Satoshis."""
    step = 10 ** (8 - units)
    return sats // step * step


def _take(land, settler, user, ware, typed):
    payer, to_address = _payer(user), _to_address(user)
    fits = most_out(to_sats(quibloom._spendable([land.pot.address], ware.asset)), ware.units)
    uptime.ensure()
    with take_turn(land, settler) as turn:
        sats = _amount_out(turn, ware, typed, fits)
        document, last_line = _statement(turn, ware, sats, to_address)
    is_right, _findings = check_statement(document)
    if not is_right:
        raise PracticeError('What you did here doesn\'t add up when it is counted again, so nothing was sent. Please tell the site admin.')
    # Slow, so not while the town is locked. record() checks that it still holds.
    try:
        cid = store_asset_metadata(document)
    except StorageUnavailable as exc:
        raise PracticeError(
            'Your statement could not be saved, because file storage (IPFS) is off. Nothing was sent, and what you have is still in town. '
            'Try again later.'
        ) from exc
    build = AtomicTransaction(payer)
    build.move(_pot(land), to_address, ware.asset, to_amount(sats), message=cid)

    def record(action):
        data = {'unit': ware.unit, 'sats': sats, 'to': to_address, 'statement': cid}
        with take_turn(land, settler, deed=('go_out', data)) as turn:
            _amount_out(turn, ware, typed, sats)
            now, now_last = _statement(turn, ware, sats, to_address)
            if (now, now_last) != (document, last_line):
                raise PracticeError('Something happened in town in the meantime. Try again.')
            before = {'carried': turn.settler.carried, 'line': turn.settler.carried_line}
            event = _go_out(turn, data)
            Settler.objects.filter(pk=settler.pk).update(carried=_balances(turn), carried_line=event.lines.last().pk)
            Shipment.objects.create(
                land=land, settler=settler, kind=Shipment.OUT, unit=ware.unit, sats=sats, action=action, statement=document, statement_cid=cid,
                before=before,
            )
    action = perform(user, 'frontier_take', f'Moved {plain(sats)} {ware.asset} from {land.title} to the wallet', build, record=record)
    return Shipment.objects.select_related('action').get(action=action)


@deeds.deed('go_out')
def _go_out(turn, data):
    turn.depart(turn.me, data['unit'], data['sats'])
    return turn.note('shipment_out')


def _amount_out(turn, ware, typed, fits):
    # One at a time, so that a payment that fails after all can always be taken back.
    if turn.settler.shipments.filter(kind=Shipment.OUT, action__status__in=ChainAction.OPEN_STATUSES).exists():
        raise PracticeError('Your last shipment is still on its way. Try again in about a minute.')
    most = most_out(turn.balance(turn.me, ware.unit), ware.units)
    if not most:
        raise PracticeError(f'You have no {ware.name} here that can be moved to a wallet.')
    if typed is None:
        # The rest stays for the next time.
        return min(most, fits) or most
    sats = to_sats(typed)
    if sats > most:
        raise PracticeError(f'You can move at most {plain(most)} {ware.name}.')
    if 0 < fits < sats:
        raise PracticeError(f'At most {plain(fits)} fits in one payment. Move that first, and the rest after it.')
    return sats


@undo_for('frontier_take')
def _undo_take(action):
    """What was sent is back in the town, and the next statement tells again of all that this one did."""
    shipment = Shipment.objects.select_related('land', 'settler').get(action=action)
    data = {'unit': shipment.unit, 'sats': shipment.sats}
    with take_turn(shipment.land, shipment.settler, deed=('come_back', data)) as turn:
        _come_back(turn, data)
        Settler.objects.filter(pk=shipment.settler_id).update(carried=shipment.before['carried'], carried_line=shipment.before['line'])


@deeds.deed('come_back')
def _come_back(turn, data):
    turn.arrive(turn.me, data['unit'], data['sats'])
    turn.note('shipment_back')


# ---------- Statements ----------

def _balances(turn):
    """unit -> satoshis of everything that the player has, also shares, which only exist in the town."""
    found = Account.objects.filter(land=turn.land, owner=turn.me, sats__gt=0).order_by('unit')
    return dict(found.values_list('unit', 'sats'))


def _who(owner, unit):
    """The other side of a line. No statement says which other player that was."""
    return 'a player' if owner.startswith('settler:') else owner or ('the network' if unit in UNITS else 'the share book')


def _statement(turn, ware, sats, to_address):
    """(the statement for sending so much of one thing out, the last line that it tells of)."""
    land, me, settler, last = turn.land, turn.me, turn.settler, turn.settler.carried_line
    events = []
    lines = Line.objects.filter(Q(source=me) | Q(target=me), land=land, pk__gt=last).select_related('event').order_by('id')
    for line in lines.iterator():
        if not events or events[-1][0] != line.event_id:
            events.append([line.event_id, line.event.at, line.event.kind, []])
        is_gain = line.target == me
        events[-1][3].append([line.unit, plain(line.sats if is_gain else -line.sats), _who(line.source if is_gain else line.target, line.unit)])
        last = line.pk
    end = _balances(turn)
    end[ware.unit] = end.get(ware.unit, 0) - sats
    previous = settler.shipments.filter(kind=Shipment.OUT).exclude(action__status=ChainAction.STATUS_FAILED).first()
    return {
        'town_statement': VERSION, 'town': land.title, 'network': land.network_mode, 'rules_hash': land.rules_hash,
        'coins': {unit: one.asset for unit, one in land.wares.items()},
        # The statement whose end this one starts from.
        'previous': previous.statement_cid if previous else '',
        'start': {unit: plain(held) for unit, held in settler.carried.items() if held},
        # In order: number, time in the town in seconds, what it was, and what came (or went, with a minus) from or to where.
        'events': events,
        'sent': {'unit': ware.unit, 'asset': ware.asset, 'amount': plain(sats), 'to': to_address},
        'end': {unit: plain(held) for unit, held in sorted(end.items()) if held},
    }, last


def check_statement(document):
    """Add everything up again from the file alone. Returns whether all of it is right, and [(what, details, whether it is right)]."""
    try:
        findings = list(_findings(document))
    except (KeyError, TypeError, ValueError, ArithmeticError, IndexError, AttributeError):
        findings = [('Format', 'This is not a statement that can be read.', False)]
    return all(ok for _what, _details, ok in findings), findings


def _exact(text):
    """An amount in satoshis. Raises ValueError for anything that isn't one."""
    sats = Decimal(str(text)) * SATS
    if not sats.is_finite() or sats != int(sats):
        raise ValueError(text)
    return int(sats)


def _findings(document):
    if document['town_statement'] != VERSION:
        yield 'Format', 'This statement was made by another version of the town.', False
        return
    held = {unit: _exact(amount) for unit, amount in document['start'].items()}
    came, went, below = {}, {}, set(unit for unit, sats in held.items() if sats < 0)
    number = time = None
    in_order = True
    for one, at, _kind, lines in document['events']:
        in_order = in_order and (number is None or one > number and at >= time)
        number, time = one, at
        for unit, amount, _who_else in lines:
            sats = _exact(amount)
            held[unit] = held.get(unit, 0) + sats
            total = came if sats > 0 else went
            total[unit] = total.get(unit, 0) + abs(sats)
        # Only after an event: within one, things can go out before others come in.
        below |= {unit for unit, *_rest in lines if held[unit] < 0}
    count = len(document['events'])
    yield 'Order', f'{count} thing{"" if count == 1 else "s"} happened, one after the other.', in_order
    sent, amount = document['sent']['unit'], _exact(document['sent']['amount'])
    is_covered = 0 < amount <= held.get(sent, 0) and document['sent']['asset'] == document['coins'][sent]
    yield 'Sent', f'{plain(amount)} left, out of {plain(max(held.get(sent, 0), 0))}.', is_covered
    held[sent] = held.get(sent, 0) - amount
    end = {unit: _exact(value) for unit, value in document['end'].items()}
    for unit in sorted({*held, *end}, key=lambda one: (UNITS.index(one) if one in UNITS else len(UNITS), one)):
        first = _exact(document['start'].get(unit, 0))
        yield unit, (
            f'{plain(first)} at first, {plain(came.get(unit, 0))} came, {plain(went.get(unit, 0))} went'
            f'{f", {plain(amount)} was sent" if unit == sent else ""}. That leaves {plain(held.get(unit, 0))}.'
        ), held.get(unit, 0) == end.get(unit, 0) and unit not in below and held.get(unit, 0) >= 0


# ---------- Quibs ----------

STAYING = (Resident.ARRIVING, Resident.HERE, Resident.LEAVING)


def room_left(settler):
    """How many more quibs fit in the cabins of a player."""
    return building.room(settler) - building.used(settler)


def _why_not_in(quib):
    """Why a quib in a wallet can't move into a town, or ''. Without asking the network."""
    if not residents.is_grown(quib):
        return 'Only fully grown quibs can live here. Raise it in Quibloom first, and bring it when it is grown.'
    if quib.frontier_stays.filter(status__in=STAYING).exists():
        return 'This quib already lives in a town.'
    # Taken out of a game a moment ago. That could still come to nothing, and it would be back in the game.
    if QuibMove.objects.filter(quib=quib, action__status__in=ChainAction.OPEN_STATUSES).exists():
        return 'This quib is still on its way to your wallet. Try again in about a minute.'
    return ''


@on_its_network
def wallet_quibs(land, user):
    """The quibs in someone's wallet that are in no town and no game, with why each can't come, or ''."""
    names = {
        name for address in user_addresses(user) for name in call('listassetbalancesbyaddress', address) or {} if '#QUIB-' in name
    }
    found = Quib.objects.filter(
        garden__network_mode=land.network_mode, status=Quib.STATUS_OUT, asset__in=names,
    ).exclude(pk__in=Resident.objects.filter(status__in=STAYING, quib__isnull=False).values('quib')).select_related('garden')
    return [(quib, _why_not_in(quib)) for quib in found]


@on_its_network
def settle_quib(land, user, asset):
    """Move a grown quib from a wallet into the town. It can work once that is in a block. Returns the Passage."""
    require_open(land)
    quib = Quib.objects.filter(
        garden__network_mode=land.network_mode, asset=str(asset or ''), status=Quib.STATUS_OUT,
    ).select_related('garden', 'vault').first()
    if quib is None:
        raise PracticeError('That is not a quib that can move into this town.')
    problem = _why_not_in(quib)
    if problem:
        raise PracticeError(problem)
    if not holds(user_addresses(user), quib.asset):
        raise PracticeError('This quib is not in your wallet. Only the person who holds it can bring it.')
    payer, settler = _payer(user, EVR, QUIB_RESERVE), play.settler_of(land, user)
    power, talent = residents.power_of(quib), residents.talent_of(quib)
    build = AtomicTransaction(payer)
    build.move(payer, quib.vault.address, quib.asset, 1)
    build.move(payer, quib.vault.address, EVR, QUIB_RESERVE)

    def record(action):
        data = {'quib': deeds.quib_facts(quib), 'power': power, 'talent': talent}
        with take_turn(land, settler, deed=('quib_coming', data)) as turn:
            # Again under the lock: it could have gone into a game or another town, or the last bed been taken.
            now = Quib.objects.get(pk=quib.pk)
            if now.status != Quib.STATUS_OUT or _why_not_in(now):
                raise PracticeError('This quib was already brought somewhere else.')
            resident = _quib_coming(turn, data)
            Passage.objects.create(resident=resident, settler=settler, kind=Passage.IN, action=action)
    _check_room(settler)
    action = perform(user, 'frontier_settle', f'Moved {quib.asset} into {land.title}', build, record=record)
    return Passage.objects.select_related('action', 'resident').get(action=action)


@deeds.deed('quib_coming')
def _quib_coming(turn, data):
    _check_room(turn.settler)
    deeds.add_quib(data['quib'])
    return Resident.objects.create(
        land=turn.land, settler=turn.settler, quib_id=data['quib']['id'], status=Resident.ARRIVING, power=data['power'], talent=data['talent'])


@deeds.deed('quib_moves')
def _quib_moves(turn, data):
    """From one status to the next, on its way in or out. Whether it really moved is on the network."""
    steps = {(Resident.ARRIVING, Resident.HERE): 'quib_arrived', (Resident.LEAVING, Resident.GONE): 'quib_left',
             (Resident.ARRIVING, Resident.GONE): '', (Resident.HERE, Resident.LEAVING): '', (Resident.LEAVING, Resident.HERE): ''}
    note = steps[data['was'], data['is']]
    if Resident.objects.filter(land=turn.land, pk=data['resident'], status=data['was']).update(status=data['is']) and note:
        turn.note(note, resident=data['resident'])


def _move_quib(resident, was, now, settler=None):
    data = {'resident': resident.pk, 'was': was, 'is': now}
    with take_turn(resident.land, settler, deed=('quib_moves', data)) as turn:
        _quib_moves(turn, data)


def _check_room(settler):
    if room_left(settler) < 1:
        raise PracticeError('Your cabins are full. Build a bigger cabin in the town, or let another quib go first.')


@undo_for('frontier_settle')
def _undo_settle(action):
    """It never came."""
    for resident in Resident.objects.filter(passages__action=action).select_related('land'):
        _move_quib(resident, Resident.ARRIVING, Resident.GONE)


def why_not_out(resident):
    """Why a quib can't leave town now, or ''."""
    if resident.is_helper:
        return 'The helper belongs to the town. It is no asset, so it can\'t leave.'
    if resident.status != Resident.HERE:
        return 'This quib is on its way. Try again in about a minute.'
    if resident.hold == Resident.PLEDGED:
        return 'This quib is security for a loan. Pay the loan back first.'
    if resident.hold:
        return 'This quib is for sale until your loan is safe again. Pay some of it back first.'
    if resident.job:
        return f'This quib is busy: {resident.get_job_display().lower()}. Let it finish or call it home first.'
    return ''


@on_its_network
def leave_town(land, user, resident):
    """Send a quib to the wallet of the player it belongs to now. resident: its number. Returns the Passage.

    What came along with it for the way back pays the network fee, and the rest of that goes to the same player.
    """
    require_ready(land)
    settler = _settler(land, user)
    number = int(resident) if isinstance(resident, int) or str(resident).isdecimal() and len(str(resident)) < 18 else 0
    found = settler.residents.filter(pk=number).select_related('quib__vault').first()
    if found is None or found.status == Resident.GONE:
        raise PracticeError('That quib is not in your town.')
    problem = why_not_out(found)
    if problem:
        raise PracticeError(problem)
    quib, to_address = found.quib, _to_address(user)

    def record(action):
        data = {'resident': found.pk, 'was': Resident.HERE, 'is': Resident.LEAVING}
        with take_turn(land, settler, deed=('quib_moves', data)) as turn:
            now = turn.settler.residents.filter(pk=found.pk).first()
            problem = 'That quib is not yours any more.' if now is None else why_not_out(now)
            if problem:
                raise PracticeError(problem)
            _quib_moves(turn, data)
            Passage.objects.create(resident=now, settler=settler, kind=Passage.OUT, action=action)

    def send(build, vault):
        # The record of its stats from Quibloom, which it keeps: whoever brings it into a game goes on from there.
        build.move(vault, to_address, quib.asset, 1, message=quib.saved_cid)
        return perform(user, 'frontier_leave', f'Moved {quib.asset} from {land.title} to the wallet', build, record=record)
    from_vault = quibs.VaultTransaction(quib, to_address)
    try:
        action = send(from_vault, from_vault.payer)
    except quibs.NoReserve:
        # Fees rose since. Nobody has to wait for their quib because of that: the wallet pays.
        from_wallet, rest = AtomicTransaction(_payer(user)), quibloom._spendable([quib.vault.address], EVR)
        if rest:
            from_wallet.move(from_vault.payer, to_address, EVR, rest)
        action = send(from_wallet, from_vault.payer)
    return Passage.objects.select_related('action', 'resident').get(action=action)


@undo_for('frontier_leave')
def _undo_leave(action):
    """It is still in town."""
    for resident in Resident.objects.filter(passages__action=action).select_related('land'):
        _move_quib(resident, Resident.LEAVING, Resident.HERE)


def _settle_passage(passage):
    resident = passage.resident
    is_in = passage.kind == Passage.IN
    data = {'resident': resident.pk, 'was': Resident.ARRIVING if is_in else Resident.LEAVING, 'is': Resident.HERE if is_in else Resident.GONE}
    with take_turn(resident.land, passage.settler, deed=('quib_moves', data)) as turn:
        if Passage.objects.filter(pk=passage.pk, settled_at=None).update(settled_at=timezone.now()):
            _quib_moves(turn, data)


# ---------- What the pages say ----------

@on_its_network
def fees(land, user):
    """About what the network asks for each thing, in EVR, and what the player has in their wallet."""
    addresses = user_addresses(user)

    def about(inputs, more):
        return quibloom.fee_for(quibloom.INPUT_BYTES * inputs + more).quantize(Decimal('0.0001'), ROUND_UP)
    bring_quib = about(3, 260)
    return {
        'bring': about(3, 260), 'take': about(3, 300), 'settle': bring_quib, 'reserve': QUIB_RESERVE, 'settle_total': bring_quib + QUIB_RESERVE,
        'leave': about(2, 175), 'wallet_evr': balance(addresses, EVR), 'wallet': {unit: balance(addresses, ware.asset) for unit, ware in land.wares.items()},
    }


def on_the_way(land, settler=None):
    """Shipments and quibs that the network or the town did not count yet."""
    is_open = Q(action__status__in=ChainAction.OPEN_STATUSES) | Q(action__status=ChainAction.STATUS_CONFIRMED, settled_at=None)
    shipments = land.shipments.filter(is_open).exclude(kind=Shipment.OUT, action__status=ChainAction.STATUS_CONFIRMED)
    passages = Passage.objects.filter(is_open, resident__land=land)
    if settler is not None:
        shipments, passages = shipments.filter(settler=settler), passages.filter(settler=settler)
    return shipments.select_related('action'), passages.select_related('action', 'resident__quib')
