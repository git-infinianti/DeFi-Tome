"""Several sites guard a town together, so that no single one of them can take its coins.

The coins and goods of a guarded town lie at an address that names the keys of its own site and of all its guards. They only move
when more than half of those keys sign. Each guard does all that happens in the town again (deeds.py) in a database of its own and
looks at its own node, and it signs a payment only if
- every deed until then gave the same result, and
- the payment goes to the address of the player who had that much, and everything else back to the town.

What each side does:
    the guard            offer()       asks the site of a town whether it may help, with a new key
                         keep_up()     asks for new deeds and does them again
    the site of the town share()       an admin chooses among the offers, and the coins move to the shared address
                         finish()      collects the signatures of a payment and sends it, also later when guards were off

All questions between them go over the relays (DeFi/calls.py), so neither needs a public address.
"""
import base64
import json
import logging
import os
import subprocess
import sys
import threading
import time
import uuid
import zlib
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from base58 import b58decode_check
from coincurve import PrivateKey, PublicKey
from django.conf import settings
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.utils import timezone

from DeFi import calls, shared_swaps
from Lightning import nostr, relays
from Lightning.chain import lock_address
from Chain.actions import fail_action, perform, undo_for
from Chain.chain import (
    EVR, MAX_INPUTS_PER_COIN, AtomicTransaction, Lock, NodeUnavailable, Party, ChainError, call, new_vault, sign_part, spendable_outputs, to_amount,
    to_sats, user_party,
)
from Chain.models import ChainAction
from Settings.networks import site_network
from Tome.locks import Busy, hold
from Tome.rpc_client import using_network_mode
from Wallet.models import WalletAddress
from Wallet.rpc import _resolve_burn_address, signed_transaction_id, submit_signed_transaction

from . import deeds, draws
from .models import CARGO, EVR as EVR_UNIT, UNITS, Deed, Guard, Keeping, KeptPayment, Land, Resident, Rune, Shipment
from .network import on_its_network
from .turn import take_turn

logger = logging.getLogger(__name__)

SERVICE = 'frontier'
LEAST, MOST = 2, 8  # guards of one town
MAX_KEEPING = 50
TIP_ROOM = 2 * 3600  # seconds. More than draws.STALE and clocks that go wrong a little
PATIENCE = 25  # seconds for an answer of a guard, which may have to catch up first
ANSWER_BYTES, QUESTION_BYTES = 200_000, 40_000
QUIET_AFTER = timedelta(minutes=30)


# ---------- Keys ----------

def public_key(wif):
    return PrivateKey(b58decode_check(wif)[1:33]).public_key.format().hex()


def needed_of(count):
    """How many of so many keys have to sign: more than half."""
    return count // 2 + 1


def script_for(keys):
    """The lock for these public keys, in hex. In a fixed order, so everybody gets the same address."""
    keys = sorted(keys)
    if not LEAST < len(keys) + 1 or len(keys) > MOST + 1 or len(set(keys)) < len(keys):
        raise ValueError('That many keys can\'t guard a town.')
    return f'{0x50 + needed_of(len(keys)):02x}' + ''.join('21' + key for key in keys) + f'{0x50 + len(keys):02x}ae'


def read_script(script):
    """(how many have to sign, the keys) of a lock that was made like that. Raises ValueError for any other."""
    data = bytes.fromhex(script)
    keys = [data[at + 1:at + 34].hex() for at in range(1, len(data) - 2, 34)]
    if script_for(keys) != script:
        raise ValueError('That is not the lock of a town.')
    return needed_of(len(keys)), keys


def lock_of(land):
    return Lock(land.pot_script, read_script(land.pot_script)[0]) if land.pot_script else None


# ---------- Packing deeds ----------

def pack(texts):
    return base64.b64encode(zlib.compress(json.dumps(texts).encode(), 9)).decode()


def unpack(text, most=40_000_000):
    reader = zlib.decompressobj()
    data = reader.decompress(base64.b64decode(text), most)
    if reader.unconsumed_tail:
        raise ValueError('That is too much at once.')
    texts = json.loads(data)
    if not isinstance(texts, list) or not all(isinstance(one, str) for one in texts):
        raise ValueError('That is no list of deeds.')
    return texts


def deeds_after(land, number, most_bytes, until=None):
    """(packed deeds after a number, how many they are), as many as fit."""
    found = Deed.objects.filter(land=land, number__gt=number).order_by('number')
    if until is not None:
        found = found.filter(number__lt=until)
    count = 2000
    while True:
        texts = list(found.values_list('body', flat=True)[:count])
        packed = pack(texts)
        if len(packed) <= most_bytes or count == 1:
            return packed, len(texts)
        count = max(1, min(count, len(texts)) * most_bytes // len(packed) * 9 // 10)


# ---------- The site of the town: offers and choosing ----------

def _own_town(body):
    network, number = body.get('network'), body.get('town')
    land = Land.objects.select_related('pot').filter(
        pk=number if type(number) is int else None, network_mode=network, status__in=(Land.STATUS_OPEN, Land.STATUS_PAUSED)).first()
    if land is None or network != site_network():
        raise calls.Refused('This town can\'t be reached now.')
    return land


def _take_offer(site, body):
    land, key = _own_town(body), body.get('key')
    try:
        PublicKey(bytes.fromhex(key))
        if len(key) != 66 or key != key.lower():
            raise ValueError(key)
    except (TypeError, ValueError) as exc:
        raise calls.Refused('That is not a key.') from exc
    guard = Guard.objects.filter(land=land, site=site).first()
    if guard is None:
        if land.guards.count() >= MAX_KEEPING:
            raise calls.Refused('This town has more offers than it can use.')
        guard = Guard.objects.create(land=land, site=site, key=key)
    elif guard.status != Guard.ACTIVE:
        Guard.objects.filter(pk=guard.pk).update(key=key, status=Guard.OFFERED, number=0, problem='')
    elif guard.key != key:
        raise calls.Refused('Your site guards this town already, with another key.')
    return {'title': land.title, 'wares': {unit: ware.asset for unit, ware in land.wares.items()}}


def _tell_deeds(site, body):
    """New deeds, all of them for a guard, and for anybody else those that hold no secret any more."""
    land, number, guard = _own_town(body), body.get('after'), None
    if type(number) is not int or number < 0:
        raise calls.Refused('Say after which deed.')
    guard = Guard.objects.filter(land=land, site=site).exclude(status=Guard.GONE).first()
    if guard:
        problem = str(body.get('problem') or '')[:300]
        if guard.status == Guard.OFFERED or number >= guard.number or problem:
            Guard.objects.filter(pk=guard.pk).update(number=number, problem=problem, seen_at=timezone.now())
    # Only those whom the admins chose. An offer alone opens nothing.
    until = None if guard and guard.status == Guard.ACTIVE else public_until(land)
    packed, count = deeds_after(land, number, ANSWER_BYTES, until)
    return {'deeds': packed, 'count': count, 'is_guard': bool(guard and guard.status == Guard.ACTIVE)}


def public_until(land):
    """The first deed that is not for everybody yet, or None. What scouts report is secret until their round is over."""
    recent = timezone.now() - 2 * timedelta(hours=int(land.rules['scout_hours']))
    return Deed.objects.filter(land=land, created_at__gt=recent, body__contains='"do":"scout"').order_by('number').values_list('number', flat=True).first()


@calls.answers(SERVICE)
def answer(site, body):
    does = {'offer': _take_offer, 'deeds': _tell_deeds, 'sign': _sign}.get(body.get('do'))
    if does is None:
        raise calls.Refused('This site knows nothing like that. It may be older than yours.')
    with using_network_mode(site_network()):
        try:
            return does(site, body)
        except ChainError as exc:
            raise calls.Refused(str(exc)) from exc


@on_its_network
def share(land, user, guard_ids):
    """Move everything in a town to an address that these guards and this site hold together. user pays. Returns the ChainAction."""
    if land.pot_script:
        raise ChainError('This town is guarded already.')
    guards = list(land.guards.filter(pk__in=guard_ids, status=Guard.OFFERED))
    if len(guards) != len(set(guard_ids)) or not LEAST <= len(guards) <= MOST:
        raise ChainError(f'Choose {LEAST} to {MOST} sites that offered to help.')
    for guard in guards:
        if guard.problem or not guard.number:
            raise ChainError('One of these sites has not checked the town yet. Wait until each says that it did.')
    old, payer, vault = land.pot, user_party(user), new_vault()
    script = script_for([public_key(vault.wif), *(guard.key for guard in guards)])
    address = lock_address(bytes.fromhex(script))
    build, sender = AtomicTransaction(payer), Party(keys={old.address: old.wif}, change=old.address)
    for ware in land.cargo.values():
        asset = ware.asset
        outputs = spendable_outputs([old.address], asset)
        if len(outputs) > MAX_INPUTS_PER_COIN:
            return _tidy(land, user, asset, outputs)
        if outputs:
            build.move(sender, address, asset, to_amount(sum(one.sats for one in outputs)))

    def record(action):
        data = {'pot': address, 'script': script, 'txid': action.txid}
        with take_turn(land, deed=('guarded', data)) as turn:
            if turn.land.pot_id != old.pk or _is_moving(land):
                raise ChainError('Something is on its way into or out of the town. Try again when it has arrived, in a few minutes.')
            WalletAddress.objects.filter(pk=vault.pk).update(address=address)
            Land.objects.filter(pk=land.pk).update(pot=vault)
            set_guarded(turn, data)
            land.guards.filter(pk__in=guard_ids).update(status=Guard.ACTIVE)
            action.details = {'land': land.pk, 'old_pot': old.pk, 'guards': [guard.pk for guard in guards]}
            action.save(update_fields=['details'])
    return perform(user, 'frontier_share', f'Moved what {land.title} holds to an address that several sites guard', build, record=record)


def _is_moving(land):
    from . import burning
    return burning.waiting(land).exists() or land.shipments.filter(action__status__in=ChainAction.OPEN_STATUSES).exists() or land.shipments.filter(
        settled_at=None, action__status=ChainAction.STATUS_CONFIRMED).exclude(kind=Shipment.OUT).exists()


def _tidy(land, user, asset, outputs):
    """Too many small payments lie at the address to move them at once. Put some together first."""
    pot = Party(keys={land.pot.address: land.pot.wif}, change=land.pot.address)
    build = AtomicTransaction(user_party(user))
    build.move(pot, land.pot.address, asset, to_amount(sum(one.sats for one in outputs[:MAX_INPUTS_PER_COIN])))
    return perform(user, 'frontier_tidy', f'Put small payments of {land.title} together', build)


@undo_for('frontier_share')
def _undo_share(action):
    """The coins are still where they were."""
    land = Land.objects.get(pk=action.details['land'])
    old = WalletAddress.objects.get(pk=action.details['old_pot'])
    data = {'pot': old.address, 'script': '', 'txid': ''}
    with take_turn(land, deed=('guarded', data)) as turn:
        Land.objects.filter(pk=land.pk).update(pot=old)
        set_guarded(turn, data)
        land.guards.filter(pk__in=action.details['guards']).update(status=Guard.OFFERED)


@deeds.deed('guarded')
def set_guarded(turn, data):
    """From now on the coins lie there, and what goes out has to follow the rules for guarded towns."""
    if turn.is_replay:
        WalletAddress.objects.filter(pk=turn.land.pot_id).update(address=data['pot'])
    turn.land.pot_script = data['script']
    Land.objects.filter(pk=turn.land.pk).update(pot_script=data['script'])


# ---------- The site of the town: signatures ----------

def pot_party(land):
    """The town as somebody whose coins a transaction spends."""
    return Party(keys={land.pot.address: land.pot.wif}, change=land.pot.address, lock=lock_of(land), busy=busy(land))


def busy(land):
    """Outputs of the town that payments spend which still wait for signatures."""
    if not land.pot_script:
        return frozenset()
    waiting = land.shipments.filter(action__signed_tx='', action__status__in=ChainAction.OPEN_STATUSES).exclude(raw='')
    return frozenset(place for raw in waiting.values_list('raw', flat=True) for place in places(raw))


def again(shipment):
    """The network refused a payment for good, for example because the coins for its fee were spent elsewhere. Make it once more.

    It spends one output of the town that every version of it did, so the network can never take two of them.
    """
    land, old = shipment.land, shipment.action
    with using_network_mode(land.network_mode):
        ware = land.cargo[shipment.unit]
        first = Deed.objects.filter(land=land, body__contains='"what":"go_out"').filter(body__contains=f'"shipment":{shipment.pk},').first()
        ours = {(one.txid, one.index) for one in spendable_outputs([land.pot.address], ware.asset)}
        pin = next(place for place in places(json.loads(first.body)['data']['raw']) if _is_ours(land, place))
        if pin not in ours:
            logger.error('%s was refused, but what it spends is gone.', shipment)
            return False
        payer = user_party(old.user)
        build = AtomicTransaction(payer)
        build.move(replace(pot_party(land), first=frozenset({pin})), shipment.statement['sent']['to'], ware.asset, to_amount(shipment.sats),
                   message='' if shipment.unit == EVR_UNIT else shipment.statement_cid)
        built = build.build()

        def record(action, raw):
            data = {'shipment': shipment.pk, 'unit': shipment.unit, 'sats': shipment.sats, 'to': shipment.statement['sent']['to'], 'raw': raw}
            with take_turn(land, shipment.settler, deed=('go_again', data)) as turn:
                if not Shipment.objects.filter(pk=shipment.pk, action=old).update(action=action, raw=raw):
                    raise ChainError('This was just done.')
                go_again(turn, data)
        start(old.user, old.kind, old.summary, built, record)
    shipment.refresh_from_db()
    return finish(shipment)


@deeds.deed('go_again')
def go_again(turn, data):
    """Nothing moves in the town: it left when the payment was made for the first time."""
    turn.note('shipment_again', shipment=data['shipment'], unit=data['unit'], sent=data['sats'], to=data['to'])


def _is_ours(land, place):
    output = call('getrawtransaction', place[0], True)['vout'][place[1]]['scriptPubKey']
    return output.get('addresses') == [land.pot.address]


def places(raw):
    return [(item['txid'], int(item['vout'])) for item in call('decoderawtransaction', raw)['vin']]


def start(user, kind, summary, built, record):
    """Write down a payment that has yet to be signed by others. Nothing is sent before that. Returns its ChainAction."""
    with transaction.atomic():
        action = ChainAction.objects.create(
            user=user, kind=kind, summary=summary[:255], txid=f'waiting-{uuid.uuid4().hex}', signed_tx='', fee_evr=built['fee'])
        record(action, built['raw'])
    return action


def finish(shipment, patience=None):
    """patience: how many seconds all of it can take, for somebody who waits.

    Collect the signatures of a payment and send it. Returns whether it was sent. Safe to call again at any time, and from several places."""
    land, action = shipment.land, shipment.action
    if action.signed_tx or action.status not in ChainAction.OPEN_STATUSES:
        return True
    lock, address = lock_of(land), land.pot.address
    with using_network_mode(land.network_mode):
        if any(call('gettxout', *place, True) is None for place in places(shipment.raw)):
            # Not sent by anybody: only this site has the signature of the player, and it never left. So it can be made once more.
            fail_action(action, 'What was to pay the network fee was spent elsewhere in the meantime.')
            shipment.refresh_from_db()
            return again(shipment)
        keys = [*user_party(action.user).keys.values(), land.pot.wif]
        signed, is_complete = sign_part(shipment.raw, keys, address, lock)
        halves, end = [signed], time.monotonic() + (patience or 10 ** 6)
        for guard in land.guards.filter(status=Guard.ACTIVE).order_by('-seen_at'):
            left = min(PATIENCE, end - time.monotonic())
            if is_complete or left < 1:
                break
            half = _ask_for_signature(land, guard, shipment, left)
            if half:
                halves.append(half)
                signed = call('combinerawtransaction', halves)
                signed, is_complete = sign_part(signed, keys, address, lock)
        if not is_complete:
            logger.info('%s waits for signatures: it has those of %s guards.', shipment, len(halves) - 1)
            return False
        txid = signed_transaction_id(signed)
        with transaction.atomic():
            # Made once more with the same coins, a payment is the very same one. What was refused gives its name to the one that is sent now.
            for old in ChainAction.objects.filter(txid=txid, status=ChainAction.STATUS_FAILED).exclude(pk=action.pk):
                ChainAction.objects.filter(pk=old.pk).update(txid=f'refused-{uuid.uuid4().hex}')
            is_mine = ChainAction.objects.filter(pk=action.pk, signed_tx='').update(signed_tx=signed, txid=txid)
        if is_mine:
            action.refresh_from_db()
            _send(action)
    return True


def _send(action):
    from Chain.actions import BroadcastUncertain
    try:
        submit_signed_transaction(action.signed_tx)
    except BroadcastUncertain:
        return  # refresh_actions() finds out later
    except Exception as exc:
        logger.info('A guarded payment %s was refused: %s', action.txid, exc)
        fail_action(action, str(exc))
        return
    ChainAction.objects.filter(pk=action.pk, status=ChainAction.STATUS_SENDING).update(status=ChainAction.STATUS_SENT)


def _ask_for_signature(land, guard, shipment, patience):
    packed, _count = deeds_after(land, guard.number, QUESTION_BYTES)
    asked = {'do': 'sign', 'network': land.network_mode, 'town': land.pk, 'shipment': shipment.pk, 'after': guard.number, 'deeds': packed}
    try:
        found = calls.ask(guard.site, SERVICE, asked, timeout=patience)
        number, half, problem = int(found['number']), found.get('hex'), str(found.get('problem') or '')[:300]
    except calls.CallError as exc:
        logger.info('The guard %s of %s did not sign: %s', guard.site[:8], land, exc)
        return ''
    except (KeyError, TypeError, ValueError):
        return ''
    Guard.objects.filter(pk=guard.pk).update(number=number, problem=problem, seen_at=timezone.now())
    if not half:
        logger.info('The guard %s of %s did not sign. It is at deed %s and says: %s', guard.site[:8], land, number, problem or 'nothing')
        return ''
    # What it sends has to be this very payment with another signature. Anything else would only spoil the others.
    if isinstance(half, str) and _same_payment(half, shipment.raw):
        return half
    logger.info('The guard %s of %s signed something else. It is at deed %s.', guard.site[:8], land, number)
    return ''


def _bones(raw):
    """A transaction without its signatures."""
    read = call('decoderawtransaction', raw)
    return (
        read['version'], read['locktime'], [(item['txid'], item['vout'], item['sequence']) for item in read['vin']],
        [(str(output['value']), output['scriptPubKey']['hex']) for output in read['vout']],
    )


def _same_payment(half, raw):
    try:
        return len(half) < 400_000 and _bones(half) == _bones(raw)
    except ChainError:
        return False


# ---------- The guard ----------

class Later(Exception):
    """This can't be said yet: the own node does not know enough."""


def folder():
    """Next to the database of the site, so that it is kept where that is."""
    found = Path(settings.DATABASES['default']['NAME']).parent / 'guarded_towns'
    found.mkdir(parents=True, exist_ok=True)
    return found


def offer(network, site, town):
    """Ask the site of a town whether this one may guard it. Returns the Keeping."""
    if network != site_network():
        raise ChainError('That town is on the other network.')
    keeping = Keeping.objects.select_related('key').filter(network_mode=network, site=site, town=town).first()
    if keeping is None:
        if Keeping.objects.count() >= MAX_KEEPING:
            raise ChainError(f'This site guards {MAX_KEEPING} towns already.')
        with using_network_mode(network):
            key = new_vault()
        try:
            keeping = Keeping.objects.create(network_mode=network, site=site, town=town, title='A town', key=key, public_key=public_key(key.wif))
        except IntegrityError:
            keeping = Keeping.objects.get(network_mode=network, site=site, town=town)
    try:
        found = calls.ask(site, SERVICE, {'do': 'offer', 'network': network, 'town': town, 'key': keeping.public_key})
        wares = {unit: str(found['wares'][unit])[:32] for unit in UNITS}
        Keeping.objects.filter(pk=keeping.pk).update(title=' '.join(str(found['title']).split())[:60] or 'A town', wares=wares)
    except calls.CallError as exc:
        if not keeping.number:
            keeping.delete()
        raise ChainError(str(exc)) from exc
    except (KeyError, TypeError) as exc:
        raise ChainError('The other site sent something that can\'t be read here. It may have another version.') from exc
    keeping.refresh_from_db()
    return keeping


def keep_up(keeping):
    """Ask for new deeds and do them again. Returns whether there may be more."""
    if keeping.problem:
        return False
    asked = {'do': 'deeds', 'network': keeping.network_mode, 'town': keeping.town, 'after': keeping.number}
    try:
        found = calls.ask(keeping.site, SERVICE, asked, timeout=PATIENCE)
        texts = unpack(found['deeds'])
    except (calls.CallError, KeyError, TypeError, ValueError, zlib.error) as exc:
        logger.info('The town %s could not be asked: %s', keeping, exc)
        return False
    Keeping.objects.filter(pk=keeping.pk).update(heard_at=timezone.now())
    if not texts:
        return False
    before = keeping.number
    learn(keeping, texts)
    if keeping.problem or keeping.number != before:
        try:
            # So that the admins there see how far this site is, without waiting for the next time.
            calls.ask(keeping.site, SERVICE, {**asked, 'after': keeping.number, 'problem': keeping.problem}, timeout=PATIENCE)
        except calls.CallError:
            pass
    return not keeping.problem and keeping.number > before


def learn(keeping, texts):
    """Do these deeds again, which follow the last one, and look up what they say about the network. Saves how far that went."""
    with using_network_mode(keeping.network_mode), _one_at_a_time(keeping) as keeping_now:
        # Another request may have brought it further meanwhile.
        first = keeping.number + 1
        keeping.number, keeping.digest, keeping.problem = keeping_now.number, keeping_now.digest, keeping_now.problem
        keeping.pot, keeping.script = keeping_now.pot, keeping_now.script
        new = [(number, text) for number, text in enumerate(texts, first) if number > keeping.number]
        if keeping.problem or not new or new[0][0] != keeping.number + 1:
            return
        rows, before = [], keeping.digest
        for number, text in new:
            rows.append((number, text, before))
            before = deeds.digest(text)
        # The payment behind a move can fail for good. Then the town takes that back, and this site has no say in it yet.
        moves = [(number, json.loads(text)['data']['script']) for number, text, _before in rows if '"what":"guarded"' in text]
        undone = {number for (number, script), (_next, after) in zip(moves, moves[1:]) if script and not after}
        result = replay(keeping, rows)
        for number, text, _before in rows:
            if number > result['number']:
                break
            try:
                with transaction.atomic():
                    if number not in undone:
                        _look_up(keeping, number, json.loads(text), result['facts'].get(str(number)))
                    keeping.number, keeping.digest = number, deeds.digest(text)
                    keeping.save(update_fields=['number', 'digest', 'pot', 'script'])
            except Later as exc:
                logger.info('%s waits at deed %s: %s', keeping, number, exc)
                return
            except deeds.Broken as exc:
                result['problem'] = f'Deed {number}: {exc}'
                break
            except NodeUnavailable as exc:
                logger.warning('%s could not look up deed %s: %s', keeping, number, exc)
                return
        if result['problem']:
            keeping.problem = result['problem'][:300]
            keeping.save(update_fields=['problem'])
            logger.error('The town %s of %s does not come out right: %s', keeping, keeping.site, keeping.problem)


@contextmanager
def _one_at_a_time(keeping):
    """Nobody else checks this town meanwhile. Yields the Keeping as it is then."""
    try:
        with hold(folder() / f'{keeping.pk}.lock'):
            yield Keeping.objects.get(pk=keeping.pk)
    except Busy as exc:
        raise ChainError('This town is being checked right now. Try again in a moment.') from exc


def check_again(keeping):
    """After an admin found out why it did not come out right, for example because this site had an older version than the town."""
    Keeping.objects.filter(pk=keeping.pk).update(problem='')


def replay(keeping, rows, where=None):
    """Run the deeds in the database of that town, in a process that knows no other."""
    database = str((where or folder()) / f'{keeping.pk}.sqlite3')
    if keeping.number == 0 and Path(database).exists() and not rows[0][2]:
        # It broke off before the first deed was counted here. All of it comes again.
        for leftover in ('', '-journal', '-wal', '-shm'):
            Path(database + leftover).unlink(missing_ok=True)
    done = subprocess.run(
        [sys.executable, str(settings.BASE_DIR / 'manage.py'), 'frontier_replay', '--database', database, '--skip-checks'],
        input=json.dumps({'deeds': rows}), capture_output=True, text=True, timeout=120, cwd=str(settings.BASE_DIR),
        env={**os.environ, 'DJANGO_DATABASE_PATH': database, 'DJANGO_SETTINGS_MODULE': 'Tome.settings', 'PYTHONHASHSEED': '0'},
    )
    if done.returncode:
        logger.error('The deeds of %s could not be done again: %s', keeping, done.stderr[-2000:])
        raise ChainError('This site could not check the town just now.')
    return json.loads(done.stdout.strip().splitlines()[-1])


def _look_up(keeping, number, body, held):
    """What the rules can't know: whether the network says the same. Raises Broken, or Later."""
    what, data = body['what'], body['data']
    if keeping.script and what not in ALLOWED:
        raise deeds.Broken('That can\'t happen any more in a town that is guarded.')
    if _latest(body['at']) > time.time() + 600:
        raise Later('That is still to come by the clock of this site.')
    _check_tip(keeping, body)
    for height, block in (body.get('blocks') or {}).items():
        if int(call('getblockcount')) < int(height):
            raise Later('The own node has not seen a block that was drawn from.')
        if call('getblockhash', int(height)) != block:
            raise deeds.Broken(f'Block {height} is another one.')
    if what == 'set_home' and data['proof'] and call('verifymessage', data['was'], data['proof'], home_text(keeping.town, data['is'])) is not True:
        raise deeds.Broken('Nobody with the old address of that player agreed to the new one.')
    if what == 'guarded':
        _check_move(keeping, number, data, held)
    elif not keeping.script:
        return  # nobody asks this site to sign anything yet, and later it looks at what is really there
    elif what in PAID_IN:
        if _paid(data['txid'], keeping.pot).get(_asset(keeping, data['unit']), 0) != data['sats']:
            raise deeds.Broken('That payment did not come in like this.')
        _count(keeping, data['txid'], number)
    elif what == 'quib_moves':
        # Only that it is there. What kind of quib it is, is the word of the site that made it.
        if data['is'] == Resident.HERE and data['was'] == Resident.ARRIVING and not _came(data['txid'], data['asset']):
            raise deeds.Broken('That quib did not come in.')
    elif what == 'rune_moves':
        if data['was'] == Rune.COMING and data['is'] == Rune.HERE and not _was_burned(data['txid'], data['asset']):
            raise deeds.Broken('That rune was not given up on the network.')
    elif what == 'go_out':
        spent = _check_payment(keeping, data)
        _count(keeping, f'out:{data["shipment"]}', number, raw=data['raw'], pin=':'.join(map(str, spent[0])), terms=_terms(data))
    elif what == 'go_again':
        payment = KeptPayment.objects.filter(keeping=keeping, name=f'out:{data["shipment"]}').first()
        if payment is None or payment.terms != _terms(data):
            raise deeds.Broken('There was no such payment.')
        if payment.pin not in {':'.join(map(str, place)) for place in _check_payment(keeping, data)}:
            raise deeds.Broken('It could be paid twice.')
        payment.raw = data['raw']
        payment.save(update_fields=['raw'])


# What a town still does once others guard it. Nothing else can put coins into its books.
ALLOWED = {
    'act', 'tick', 'join', 'status', 'set_home', 'come_in', 'go_out', 'go_again', 'quib_coming', 'quib_moves', 'rune_moves', 'rent_release',
    # The rent of the town helper (hire.py) and of the night district (night.py), and the district opening or closing.
    'helper_hired', 'night_rent', 'night',
}
# Deeds of a payment into the pot. Each is looked up on the network and counted once, whoever paid it.
PAID_IN = {'come_in', 'helper_hired', 'night_rent'}


def _latest(at):
    """The time of a town as a time of the clock on the wall. It never runs ahead of that, and stands still during a break."""
    return at


def _check_tip(keeping, body):
    """A draw has to come from a block that nobody could know. The town names it by the newest block that it knew."""
    height = (body.get('tip') or 0) + draws.AHEAD
    if not body.get('tip') or int(call('getblockcount')) < height:
        return
    if int(call('getblock', call('getblockhash', height))['time']) < _latest(body['at']) - TIP_ROOM:
        raise deeds.Broken('It drew from a block that was known already.')


def _terms(data):
    return f'{data["unit"]} {data["sats"]} {data["to"]}'


def _count(keeping, name, number, **more):
    if KeptPayment.objects.filter(keeping=keeping, name=name).exists():
        raise deeds.Broken('This payment was counted before.')
    KeptPayment.objects.create(keeping=keeping, name=name, deed=number, **more)


def home_text(town, address):
    """What the old address of a player signs when what they take out is to go to another one from now on."""
    return f'What I take out of the Quib Frontier town {town} goes to {address} from now on.'


def _came(txid, asset):
    return any((output['scriptPubKey'].get('asset') or {}).get('name') == asset for output in _in_a_block(txid)['vout'])


def _was_burned(txid, asset):
    burn = _resolve_burn_address('global_burn_address')
    return any(_lies(output)[0] == asset and output['scriptPubKey'].get('addresses') == [burn] for output in _in_a_block(txid)['vout'])


def _in_a_block(txid):
    try:
        read = call('getrawtransaction', txid, True)
    except NodeUnavailable as exc:
        raise Later('The own node does not know that transaction.') from exc
    if not int(read.get('confirmations') or 0):
        raise Later('That transaction is in no block yet.')
    return read


def _asset(keeping, unit):
    return EVR if unit == EVR_UNIT else keeping.wares[unit]


def _lies(output):
    """(what an output of a transaction holds, how many satoshis): an asset, or else EVR."""
    asset = output['scriptPubKey'].get('asset')
    return (asset['name'], to_sats(asset.get('amount', 1))) if asset else (EVR, to_sats(output['value']))


def _paid(txid, address):
    """asset -> satoshis that a transaction in a block pays to an address, less what it spends from there: change is no payment."""
    found, read = Counter(), _in_a_block(txid)
    outputs = [(1, output) for output in read['vout']]
    outputs += [(-1, call('getrawtransaction', item['txid'], True)['vout'][int(item['vout'])]) for item in read['vin'] if 'txid' in item]
    for sign, output in outputs:
        if output['scriptPubKey'].get('addresses') == [address]:
            name, sats = _lies(output)
            found[name] += sign * sats
    return found


def _check_move(keeping, number, data, held):
    """The coins lie at an address where this site has a say, and all of them do."""
    if not data['script']:
        if keeping.script:
            raise deeds.Broken('The town tried to get its coins back for itself.')
        return
    if keeping.script:
        raise deeds.Broken('The town tried to change who guards it.')
    try:
        _needed, keys = read_script(data['script'])
    except (ValueError, IndexError) as exc:
        raise deeds.Broken('Its coins are not locked like those of a guarded town.') from exc
    if lock_address(bytes.fromhex(data['script'])) != data['pot']:
        raise deeds.Broken('Its address does not belong to that lock.')
    if keeping.public_key not in keys:
        raise deeds.Broken('It is guarded by others.')
    paid = _paid(data['txid'], data['pot'])
    if any(paid[_asset(keeping, unit)] < held[unit] for unit in CARGO):
        raise deeds.Broken('The town does not hold all that it counts.')
    # Or the same coins could be counted once more as somebody's payment.
    _count(keeping, data['txid'], number)
    keeping.pot, keeping.script = data['pot'], data['script']


def _check_payment(keeping, data):
    """A payment that this site is to sign: one amount to one player, and the rest back. Returns the outputs of the town that it spends."""
    read, asset = call('decoderawtransaction', data['raw']), _asset(keeping, data['unit'])
    spent, came = [], 0
    for item in read['vin']:
        try:
            source = call('getrawtransaction', item['txid'], True)['vout'][int(item['vout'])]
        except NodeUnavailable as exc:
            raise Later('The own node does not know what is spent.') from exc
        if source['scriptPubKey'].get('addresses') != [keeping.pot]:
            continue
        name, sats = _lies(source)
        if name != asset:
            raise deeds.Broken('The payment spends something else of the town too.')
        came += sats
        spent.append((item['txid'], int(item['vout'])))
    back = sent = 0
    for output in read['vout']:
        (name, sats), to = _lies(output), output['scriptPubKey'].get('addresses')
        if name != asset:
            continue
        if to == [keeping.pot]:
            back += sats
        elif to == [data['to']]:
            sent += sats
        elif asset != EVR:
            # Other EVR in it is what the wallet of the player gets back from its own. What the town loses is counted below, so the
            # network fee can't come from it.
            raise deeds.Broken('The payment goes to somebody else too.')
    if not spent or came - back != data['sats'] or sent < data['sats']:
        raise deeds.Broken('The payment is not what the player had.')
    return spent


def _sign(site, body):
    """Sign a payment of a town that this site guards, if everything until then came out right."""
    number, town = body.get('shipment'), body.get('town')
    keeping = Keeping.objects.select_related('key').filter(
        network_mode=body.get('network'), site=site, town=town if type(town) is int else None).first()
    if keeping is None or type(number) is not int:
        raise calls.Refused('This site does not guard that town.')
    if body.get('after') == keeping.number and body.get('deeds') and not keeping.problem:
        try:
            learn(keeping, unpack(body['deeds']))
        except (ValueError, zlib.error) as exc:
            raise calls.Refused('These deeds can\'t be read.') from exc
    Keeping.objects.filter(pk=keeping.pk).update(heard_at=timezone.now())
    found = {'number': keeping.number, 'problem': keeping.problem, 'hex': ''}
    payment = KeptPayment.objects.filter(keeping=keeping, name=f'out:{number}').exclude(raw='').first()
    if keeping.problem or payment is None or not keeping.script:
        return found
    lock = Lock(keeping.script, read_script(keeping.script)[0])
    found['hex'], _is_complete = sign_part(payment.raw, [keeping.key.wif], keeping.pot, lock)
    Keeping.objects.filter(pk=keeping.pk).update(signed=keeping.signed + 1)
    return found


# ---------- From time to time ----------

def work(rounds=20):
    """Bring the towns that this site guards up to date, and collect signatures that are missing. Returns how many problems there were."""
    if not relays.is_configured():
        return 0
    network, problems = site_network(), 0
    for keeping in Keeping.objects.filter(network_mode=network, problem=''):
        try:
            for _round in range(rounds):
                if not keep_up(keeping):
                    break
        except Exception:
            problems += 1
            logger.exception('The town %s could not be checked.', keeping)
        problems += bool(keeping.problem)
    refused = Shipment.objects.filter(
        kind=Shipment.OUT, action__status=ChainAction.STATUS_FAILED, land__network_mode=network).exclude(raw='').select_related('land__pot', 'action__user', 'settler')
    for shipment, do in [*((one, again) for one in refused), *((one, finish) for one in waiting_for_signatures())]:
        try:
            do(shipment)
        except Exception:
            problems += 1
            logger.exception('The payment %s could not be finished.', shipment)
    return problems


_working = threading.Lock()
_worked = [0.0]
EVERY = 60  # seconds


def work_soon(at_once=False):
    """work() beside everything else, once a minute at most. For the worker of the site, which must not wait for slow answers."""
    now = time.monotonic()
    if not at_once and _worked[0] and now - _worked[0] < EVERY or not _working.acquire(blocking=False):
        return
    _worked[0] = now

    def run():
        try:
            close_old_connections()
            work()
        except Exception:
            logger.exception('The guarded towns could not be looked at.')
        finally:
            _working.release()
            connection.close()
    threading.Thread(target=run, name='frontier-guards', daemon=True).start()


def waiting_for_signatures(land=None):
    found = Shipment.objects.filter(
        action__signed_tx='', action__status__in=ChainAction.OPEN_STATUSES, land__network_mode=site_network()).exclude(raw='')
    return (found if land is None else found.filter(land=land)).select_related('land__pot', 'action__user').order_by('id')


def own_site():
    return nostr.public_key(shared_swaps.site_key())


