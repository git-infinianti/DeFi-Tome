"""The passport of a quib: its whole life on one page, each part with the record that proves it.

A quib is one unique asset on Evrmore. Its metadata on IPFS holds its draw, the transfers that moved it carry the records of its stats,
the towns of Quib Frontier keep every change in a public record that other sites do again, the Quibery chains each desk into a
player's record, and a keeper's mark carries the care behind it. This page only reads all of that and puts it in order. It adds no
rule and changes nothing.

It names no player. The owners are numbered in the order they first had it, so that anyone can see how often it changed hands
without learning who had it.

    passport.life(quib)          the stamps, in chapters
    /arcade/quibloom/quib/ID/passport/            the page
    /arcade/quibloom/quib/ID/passport/?file=1     the same as JSON, for wallets, explorers and other copies of DeFi Tome
"""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

import httpx

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from Chain.models import ChainAction
from Media.asset_metadata import read_asset_metadata
from Media.kubo_api import KuboAPIUploader, StorageUnavailable

from . import art, rules
from .care import BABY, EGG, EVOLVED
from .models import ProofEntry, Quib, QuibMove

VERSION = 1
# What a look at IPFS found is kept this long; a failed look only briefly, so the page tries again soon.
METADATA_KEPT_SECONDS = 24 * 3600
METADATA_RETRY_SECONDS = 60

CHAPTERS = (
    ('born', 'Born', 'How it came to be, and the draw that fixed its looks.'),
    ('raised', 'Raised', 'Where it grew up: in a Quibloom game, or in the daycare of a town.'),
    ('owners', 'Owners', 'Who had it, numbered in the order they first did. No names.'),
    ('games', 'Quibloom games', 'Every time it went into a game, or out of one to a wallet.'),
    ('towns', 'Towns', 'The towns of Quib Frontier it lived in, and the work it did there.'),
    ('daycare', 'Daycare', 'Quiblings it was raised with, or raised itself.'),
    ('family', 'Family', 'The two quibs it hatched from, its own eggs, and how it retired.'),
    ('desks', 'Quibery desks', 'The desks it sat at as a clerk, and the seals that work helped earn.'),
    ('marks', 'Keeper\'s marks', 'Marks on Evrmore whose proof counts the care it got.'),
    ('runes', 'Runes', 'Runes it made as an artisan, repaired or wore.'),
    ('records', 'Records', 'What is stored about it on IPFS, and which transaction carries each.'),
)
EMPTY = {
    'raised': 'It has not grown up yet.',
    'towns': 'It has not lived in a town yet.',
    'daycare': 'It has not been to a daycare.',
    'family': 'It has no parents on record and has had no eggs.',
    'desks': 'It has not sat at a desk in the Quibery.',
    'marks': 'No keeper\'s mark counts its care yet.',
    'runes': 'It has not made, repaired or worn a rune.',
}
# Town work that is counted, not listed: the kind of note -> (one, many).
WORK = {'gather': ('gathering trip', 'gathering trips'), 'salvage': ('salvage in a storm', 'salvages in storms'),
        'shift': ('night shift', 'night shifts')}
LIVE = (ChainAction.STATUS_SENT, ChainAction.STATUS_CONFIRMED)
ORDINALS = ('first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth')


@dataclass
class Proof:
    """Where to check one thing. kind: tx, asset, ipfs, deed, payout, entry or page."""

    kind: str
    label: str
    value: str = ''
    url: str = ''
    note: str = ''
    # The network a page of this site needs, when it only opens on that one.
    network: str = ''


@dataclass
class Stamp:
    at: datetime
    chapter: str
    title: str
    detail: str = ''
    proofs: list = field(default_factory=list)
    # Another quib that this one met, with its name and passport, when it may be shown.
    other: dict = field(default_factory=dict)


# ---------- Proofs ----------

def _tx(action, label='The transaction'):
    return Proof('tx', label, action.txid, f'{reverse("transaction_detail", args=[action.txid])}?network={action.network_mode}')


def _asset(name, network, label='The asset'):
    return Proof('asset', label, name, f'{reverse("explorer_asset_detail", args=[name])}?network={network}')


def ipfs_url(cid):
    gateways = getattr(settings, 'IPFS_PUBLIC_GATEWAY_URLS', None) or ['https://ipfs.io/ipfs/']
    return f'{str(gateways[0]).rstrip("/")}/{cid}'


def _ipfs(cid, label, note=''):
    return Proof('ipfs', label, cid, ipfs_url(cid), note)


def _moment(seconds):
    return datetime.fromtimestamp(float(seconds), timezone.utc)


def _name(quib):
    """Its name, or 'An egg' while nothing about its looks may be shown."""
    if quib is None:
        return ''
    stage = pet_of(quib).get('stage', EGG)
    return 'An egg' if stage == EGG or not quib.traits else art.title(quib.traits)


def _other(quib):
    return {'name': _name(quib), 'url': reverse('quibloom_passport', args=[quib.pk])} if quib and quib.pk else {}


def pet_of(quib):
    """The pet of a quib as it was seen last, as the quib page has it."""
    if quib.status == Quib.STATUS_PLAYING:
        return quib.keeper.pet or {}
    if quib.status == Quib.STATUS_OUT or quib.left_reason in (Quib.LEFT_REROLL, Quib.LEFT_RETIRED):
        return quib.pet or {}
    if quib.status not in (Quib.STATUS_LEFT, Quib.STATUS_BURNED):
        return quib.pet or {}
    last = quib.left_entry or quib.keeper.proof_entries.filter(kind=ProofEntry.KIND_CARE, data__quib=quib.asset).last()
    return last.data['pet'] if last else {'stage': BABY, 'form': quib.traits.get('kind')}


# ---------- The town record ----------

class _Towns:
    """Deeds of the towns, looked up once each. A note in a town is written in the same turn as its deed, which follows it."""

    def __init__(self):
        from Frontier import guards
        self._guards, self._public = guards, {}

    def deed_proof(self, event):
        from Frontier.models import Deed
        land = event.land
        deed = Deed.objects.filter(land=land, created_at__gte=event.created_at).order_by('number').first()
        if deed is None or f'"at":{event.at},' not in deed.body:
            return None
        if land.pk not in self._public:
            self._public[land.pk] = self._guards.public_until(land)
        until = self._public[land.pk]
        held = until is not None and deed.number >= until
        return Proof(
            'deed', f'Deed {deed.number} in the record of {land.title}', deed.digest, reverse('frontier_record', args=[land.pk]),
            'Secret for a few hours, like all that scouts see, then public.' if held else
            'Download the record there and do it again: the sites that guard the town did.', land.network_mode,
        )


# ---------- Gathering ----------

class _Life:
    def __init__(self, quib):
        self.quib, self.network = quib, quib.garden.network_mode
        self.stamps, self.sightings = [], []
        self.towns = _Towns()

    def add(self, *args, **kwargs):
        stamp = Stamp(*args, **kwargs)
        self.stamps.append(stamp)
        return stamp

    def saw(self, at, user_id, how, proofs, bought=False):
        """Somebody had it at that moment. bought: it went to them in the game, by a sale."""
        if user_id:
            self.sightings.append((at, user_id, how, proofs, bought))

    # -- Born, games, raised in Quibloom --

    def moves(self, is_egg):
        quib = self.quib
        moves = quib.moves.filter(action__status__in=LIVE).select_related('action', 'keeper__garden').order_by('id')
        for move in moves:
            title = move.keeper.garden.title
            proof = _tx(move.action)
            if move.kind == QuibMove.KIND_MAKE:
                home = quib.home
                detail = f'Made as a unique asset in {home.title}, paid for by its first owner. The draw that fixed its looks was sealed before they paid.'
                if quib.won_level is not None:
                    detail += f' Its level was won on a daily wheel of a casino: {rules.RARITIES[quib.won_level]}.'
                proofs = [proof, _asset(quib.asset, self.network)]
                if not is_egg:
                    # Until it hatches, nothing about its looks is shown, as on its own page.
                    if quib.metadata_cid:
                        proofs.append(_ipfs(quib.metadata_cid, 'Its metadata', 'The asset points to it. It holds the draw, which anyone can do again.'))
                    proofs.append(Proof('page', 'Was the draw fair?', url=reverse('quibloom_quib', args=[quib.pk])))
                self.add(move.created_at, 'born', 'Made', detail, proofs)
                self.saw(move.created_at, move.keeper.user_id, 'paid for it', [proof])
                for parent in quib.parents:
                    # Its parents (families.py): their levels made its rarer levels more likely.
                    family = [proof] + ([_ipfs(quib.family_cid, 'The record of the family', 'Both parents\' transfers carry it.')] if quib.family_cid else [])
                    self.add(move.created_at, 'family', 'Hatched from an egg of two quibs', 'One of its parents.', family, other=_other(parent))
            elif move.kind == QuibMove.KIND_PARENT:
                egg = QuibMove.objects.filter(action=move.action, kind=QuibMove.KIND_MAKE).select_related('quib').first()
                self.add(move.created_at, 'family', 'Had an egg', 'It stayed with its owner, who paid for the egg.', [proof],
                         other=_other(egg.quib) if egg else {})
            elif move.kind == QuibMove.KIND_RETIRE:
                proofs = [proof] + ([_ipfs(quib.retired_cid, 'The record of its retirement', 'The transaction carries it.')] if quib.retired_cid else [])
                self.add(move.created_at, 'family', 'Retired as a keepsake', 'It stays with its holder and earns nothing any more.', proofs)
            elif move.kind == QuibMove.KIND_BRING_IN:
                self.add(move.created_at, 'games', f'Brought into {title}', 'Its stats went on from where they stood.', [proof])
                self.saw(move.created_at, move.keeper.user_id, f'brought it into {title}', [proof])
            elif move.kind == QuibMove.KIND_TAKE_OUT:
                self.add(move.created_at, 'games', f'Taken out of {title} to a wallet', 'Time stands still for it in a wallet.', [proof])
                self.saw(move.created_at, move.keeper.user_id, f'took it out of {title}', [proof])
            elif move.kind == QuibMove.KIND_BURN:
                why = {Quib.LEFT_REROLL: 'Its player burned it for a new quib.', Quib.LEFT_UNPAID: 'Its upkeep was not paid.',
                       Quib.LEFT_NEGLECT: 'It was neglected.',
                       Quib.LEFT_RETIRED: 'It retired after a long life, and its holder burned it for a small reward.'}.get(quib.left_reason, '')
                proofs = [proof] + ([_ipfs(quib.burn_proof_cid, 'Why, played again', 'The transaction carries it.')] if quib.burn_proof_cid else [])
                self.add(move.created_at, 'born', 'Destroyed for good', why, proofs)

    def raised_in_quibloom(self):
        """The bonus for growing up is sealed into a proof entry, which a payout's proof carries."""
        quib = self.quib
        entry = ProofEntry.objects.filter(kind=ProofEntry.KIND_GROWN, data__quib=quib.asset).select_related('keeper__garden', 'payout').first()
        if entry is None:
            return False
        garden = entry.keeper.garden
        proofs = []
        if entry.payout_id:
            payout = entry.payout
            proofs.append(Proof('payout', 'The payout that carries it, played again', payout.proof_cid, reverse('quibloom_proof', args=[payout.pk])))
            if payout.proof_cid:
                proofs.append(_ipfs(payout.proof_cid, 'That proof on IPFS'))
        else:
            proofs.append(Proof('entry', 'A sealed care entry, not collected yet', f'Entry {entry.pk}',
                                note='It becomes part of the proof of the next payout of its owner.'))
        form = str(entry.data.get('form') or '').capitalize()
        self.add(_moment(entry.data['care_until']) if entry.data.get('care_until') else entry.created_at, 'raised',
                 f'Grew up in {garden.title}', f'It grew into a {form} with care in Quibloom.' if form else 'It grew up with care in Quibloom.', proofs)
        return True

    # -- Towns and daycare --

    def towns_and_daycare(self):
        from Frontier.models import Event, Passage, Quibling, Resident
        quib = self.quib
        stays = Resident.objects.filter(quib=quib).select_related('land', 'settler').order_by('id')
        raised_here = False
        for stay in stays:
            land, town = stay.land, stay.land.title
            passages = {passage.kind: passage for passage in Passage.objects.filter(resident=stay, action__status__in=LIVE).select_related('action')}
            events = list(Event.objects.filter(land=land, data__resident=stay.pk).select_related('land', 'settler').order_by('id'))
            coming = passages.get(Passage.IN)
            was_young = Quibling.objects.filter(resident=stay).exists()
            if coming:
                self.saw(coming.created_at, stay.settler.user_id, f'brought it to {town}', [_tx(coming.action)])
            work = {}
            for event in events:
                deed = self.towns.deed_proof(event)
                proofs = [deed] if deed else []
                kind, data = event.kind, event.data
                if kind in WORK:
                    work[kind] = work.get(kind, 0) + 1
                elif kind == 'quib_arrived':
                    proofs = ([_tx(coming.action, 'The transfer into town')] if coming else []) + proofs
                    self.add(event.created_at, 'towns', f'Arrived in {town}',
                             'It came as a quibling, to be raised in the daycare.' if was_young else 'It settled down to work.', proofs)
                    if was_young:
                        self.add(event.created_at, 'daycare', f'Came to the daycare of {town}', 'Too young to work, it waited for a grown quib of the town to raise it.', proofs)
                elif kind == 'quib_left':
                    going = passages.get(Passage.OUT)
                    self.add(event.created_at, 'towns', f'Left {town} for a wallet', '',
                             ([_tx(going.action, 'The transfer to the wallet')] if going else []) + proofs)
                elif kind == 'buy_quib':
                    self.add(event.created_at, 'towns', f'Bought in {town}',
                             f'A loan it was security for went bad, and another player bought it for {data.get("price")} of the town\'s coin.', proofs)
                    if event.settler_id:
                        self.saw(event.created_at, event.settler.user_id, f'bought it in {town}', proofs, bought=True)
                elif kind == 'rent_take':
                    self.add(event.created_at, 'towns', f'Rented out in {town}',
                             f'Another player rented it for {data.get("days")} days. Its owner stayed its owner.', proofs)
                elif kind == 'daycare_grown':
                    raised_here = True
                    caretaker = Resident.objects.filter(pk=data.get('caretaker')).select_related('quib').first()
                    taker = caretaker and caretaker.quib
                    self.add(event.created_at, 'raised', f'Grew up in the daycare of {town}',
                             f'A grown quib of the town looked after it until it was grown{", " + _name(taker) if taker else ""}.', proofs,
                             other=_other(taker))
                    self.add(event.created_at, 'daycare', f'Grew up in the daycare of {town}', '', proofs, other=_other(taker))
                elif kind == 'daycare_cared':
                    caretaker = Resident.objects.filter(pk=data.get('caretaker')).select_related('quib').first()
                    self.add(event.created_at, 'daycare', f'Got a caretaker in {town}', '', proofs, other=_other(caretaker and caretaker.quib))
                elif kind == 'daycare_unpaid':
                    self.add(event.created_at, 'daycare', f'Sent home from the daycare of {town}', 'Its upkeep ran out before it was grown.', proofs)
                elif kind == 'rune_on':
                    self.add(event.created_at, 'runes', f'Wore a rune in {town}', 'It made it better at one job until it wore out.', proofs)
            if work:
                parts = [f'{count} {WORK[kind][0 if count == 1 else 1]}' for kind, count in work.items()]
                until = events[-1].created_at if events else stay.created_at
                self.add(until, 'towns', f'Worked in {town}', ', '.join(parts).capitalize() + '.',
                         [Proof('deed', f'Every one is in the record of {land.title}', url=reverse('frontier_record', args=[land.pk]), network=land.network_mode)])
            # Quiblings it raised, as the caretaker.
            for event in Event.objects.filter(land=land, kind='daycare_grown', data__caretaker=stay.pk).select_related('land').order_by('id'):
                young = Resident.objects.filter(pk=event.data.get('resident')).select_related('quib').first()
                deed = self.towns.deed_proof(event)
                self.add(event.created_at, 'daycare', f'Raised a quibling in {town}', 'It looked after a young quib until it was grown. Its owner got the upkeep.',
                         [deed] if deed else [], other=_other(young and young.quib))
            self.runes_of(stay)
        return raised_here

    def runes_of(self, stay):
        from Frontier.models import Craft, Event, Repair
        land, town = stay.land, stay.land.title
        for craft in Craft.objects.filter(resident=stay, status=Craft.DONE).select_related('rune'):
            event = Event.objects.filter(land=land, kind='rune_made', data__craft=craft.pk).select_related('land').first()
            rune = craft.rune
            proofs = [self.towns.deed_proof(event)] if event else []
            if rune and rune.asset:
                proofs.append(_asset(rune.asset, land.network_mode, 'The rune as an asset'))
                if rune.metadata_cid:
                    proofs.append(_ipfs(rune.metadata_cid, 'Its metadata'))
            level = rules.RARITIES[rune.level] if rune else ''
            self.add(event.created_at if event else stay.created_at, 'runes', f'Made a rune in {town}',
                     f'A player funded it as an artisan. The rune came out {level.lower()}; its level was drawn from a block that nobody had mined yet.'
                     if level else 'A player funded it as an artisan.', [proof for proof in proofs if proof])
        for repair in Repair.objects.filter(resident=stay, status=Repair.DONE):
            event = Event.objects.filter(land=land, kind='rune_repaired', data__repair=repair.pk).select_related('land').first()
            result = dict(Repair.RESULTS).get(repair.result, '')
            deed = self.towns.deed_proof(event) if event else None
            self.add(event.created_at if event else stay.created_at, 'runes', f'Repaired a rune in {town}',
                     f'{result}.{" It made the rune itself, so it repairs best." if repair.is_maker else ""}', [deed] if deed else [])

    # -- The Quibery --

    def desks(self):
        from Quibery.models import Entry, Seal
        from Quibery.rules import DESK_NAMES
        quib = self.quib
        entries = Entry.objects.filter(kind__in=('seat', 'unseat'), data__quib=quib.asset).select_related('vault').order_by('created_at', 'number')
        # While it sat at a desk: (vault, since, until or None).
        spells, open_spells = [], {}
        for entry in entries:
            desk = DESK_NAMES.get(entry.data.get('desk'), str(entry.data.get('desk', '')).capitalize())
            proof = Proof('entry', f'Entry {entry.number} of its owner\'s Quibery record', entry.hash,
                          note='Each entry holds the hash of the one before. A Quibery seal repeats the last one.')
            when = _moment(entry.data['at']) if entry.data.get('at') else entry.created_at
            if entry.kind == 'seat':
                open_spells.setdefault(entry.vault_id, when)
                self.add(when, 'desks', f'Sat down at the {desk.lower()}\'s desk', 'It worked as a clerk and stayed in its owner\'s wallet.', [proof])
                self.saw(when, entry.vault.user_id, 'gave it a desk in the Quibery', [proof])
            else:
                why = {'moved': 'It moved to another desk.', 'replaced': 'Another clerk took its place.', 'gone': 'It left its owner\'s wallet.'}
                self.add(when, 'desks', f'Left the {desk.lower()}\'s desk', why.get(entry.data.get('why'), ''), [proof])
                if entry.vault_id in open_spells:
                    spells.append((entry.vault_id, open_spells.pop(entry.vault_id), when))
        spells += [(vault_id, since, None) for vault_id, since in open_spells.items()]
        shown = set()
        for vault_id, since, until in spells:
            seals = Seal.objects.filter(vault_id=vault_id, created_at__gte=since).select_related('action')
            for seal in (seals.filter(created_at__lte=until) if until else seals):
                if seal.pk in shown:
                    continue
                shown.add(seal.pk)
                proofs = [_asset(seal.asset, seal.action.network_mode, 'The seal'), _tx(seal.action)]
                if seal.metadata_cid:
                    proofs.append(_ipfs(seal.metadata_cid, 'The work behind it'))
                self.add(seal.created_at, 'desks', f'Helped earn a Quibery seal of rank {seal.rank}',
                         'Its owner earned the seal while it worked at a desk.', proofs)

    # -- Keeper's marks --

    def marks(self):
        from . import marks
        quib = self.quib
        cared = ProofEntry.objects.filter(kind=ProofEntry.KIND_CARE, data__quib=quib.asset)
        claims = ChainAction.objects.filter(kind=marks.CLAIM, status__in=LIVE, network_mode=self.network).order_by('id')
        titles = {code: title for code, _days, title in marks.LEVELS}
        for action in claims:
            if not cared.filter(keeper__user=action.user_id, created_at__lte=action.created_at).exists():
                continue
            badge = action.details.get('badge', '')
            title = titles.get(badge.rsplit('#', 1)[-1], 'A keeper\'s mark')
            proofs = [_tx(action, 'The badge going on the address'), _asset(badge, self.network, 'The badge')] if badge else [_tx(action)]
            if action.details.get('proof_cid'):
                proofs.append(_ipfs(action.details['proof_cid'], 'The care behind it, played again', 'The badge carries it as its message.'))
            self.add(action.created_at, 'marks', f'Its care counted toward {title}',
                     f'A keeper\'s mark for {action.details.get("days", "")} good days of care. The proof lists every care entry that counted, this quib\'s too.',
                     proofs)

    # -- Records --

    def records(self, is_egg):
        quib = self.quib
        if quib.image_cid and not is_egg:
            self.add(quib.created_at, 'records', 'Its picture', 'The metadata points to it.', [_ipfs(quib.image_cid, 'The picture')])
        taken = quib.moves.filter(kind=QuibMove.KIND_TAKE_OUT, action__status__in=LIVE).select_related('action').last()
        if quib.saved_cid and not is_egg:
            at = _moment(quib.saved['taken_out']) if quib.saved.get('taken_out') else quib.created_at
            proofs = [_ipfs(quib.saved_cid, 'Its stats')] + ([_tx(taken.action, 'The transfer that carries them')] if taken else [])
            self.add(at, 'records', 'Its stats when it was last taken out', 'Whatever game it goes into next starts from exactly these.', proofs)

    # -- Owners --

    def owners(self):
        """A stamp each time it is seen with somebody new. Returns how many owners it had."""
        seen, last = {}, None
        for at, user_id, how, proofs, bought in sorted(self.sightings, key=lambda one: one[0]):
            if user_id == last:
                continue
            last = user_id
            if user_id in seen:
                number = seen[user_id]
                self.add(at, 'owners', f'Back with its {_ordinal(number)} owner', f'Its {_ordinal(number)} owner {how}.', proofs)
                continue
            number = seen[user_id] = len(seen) + 1
            if number == 1:
                self.add(at, 'owners', 'Its first owner', f'They {how}.', proofs)
            else:
                detail = f'They {how}.'
                if not bought:
                    detail += ' It reached them in a wallet; every transfer there is on the network.'
                self.add(at, 'owners', f'Its {_ordinal(number)} owner', detail, proofs + [_asset(self.quib.asset, self.network, 'Every transfer of it')])
        return len(seen)


def _ordinal(number):
    return ORDINALS[number - 1] if number <= len(ORDINALS) else f'{number}th'


def life(quib):
    """Everything about a quib that its records show, in chapters. It names no player."""
    found = _Life(quib)
    stage = pet_of(quib).get('stage', EGG)
    found.moves(stage == EGG)
    in_town = found.towns_and_daycare()
    in_game = found.raised_in_quibloom()
    if not in_town and not in_game and stage == EVOLVED:
        # A game whose growing up pays no bonus seals no entry for it. The stats record then shows it.
        proofs = [_ipfs(quib.saved_cid, 'Its stats, grown')] if quib.saved_cid else []
        found.add(quib.created_at, 'raised', f'Grew up in {quib.home.title}', 'It grew up with care in Quibloom.', proofs)
    found.desks()
    found.marks()
    found.records(stage == EGG)
    owners = found.owners()
    stamps = sorted(found.stamps, key=lambda stamp: stamp.at)
    chapters = []
    for key, title, about in CHAPTERS:
        inside = [stamp for stamp in stamps if stamp.chapter == key]
        chapters.append({'key': key, 'title': title, 'about': about, 'stamps': inside, 'empty': EMPTY.get(key, '')})
    raised = next((stamp for stamp in stamps if stamp.chapter == 'raised'), None)
    return {
        'stamps': stamps, 'chapters': chapters, 'owners': owners, 'stage': stage,
        'raised': raised.title if raised else ('Still an egg' if stage == EGG else 'Not grown yet'),
        'towns': len({stamp.title for stamp in stamps if stamp.chapter == 'towns' and stamp.title.startswith('Arrived in ')}),
        'proofs': sum(len(stamp.proofs) for stamp in stamps),
    }


# ---------- Its metadata ----------

def metadata(quib):
    """What its metadata on IPFS says, read as the Evrmore specification has it. None when it can't be read now."""
    if not quib.metadata_cid:
        return None
    key = f'quib-passport-metadata-{quib.metadata_cid}'
    found = cache.get(key)
    if found is None:
        try:
            payload = KuboAPIUploader(timeout=3).download_json(quib.metadata_cid)
            read = read_asset_metadata(payload, quib.asset)
        except (OSError, ValueError, StorageUnavailable, httpx.HTTPError, httpx.InvalidURL):
            cache.set(key, {}, METADATA_RETRY_SECONDS)
            return None
        about = read.extra.get('evrmore_asset') if isinstance(read.extra.get('evrmore_asset'), dict) else {}
        found = {
            'rows': [row for row in read.rows if row['key'] != 'image_url'], 'problems': list(read.problems),
            # Only when the specification's own field did not hold them, which the rows show already.
            'keywords': '' if 'keywords' in read.fields else str(read.extra.get('keywords') or ''),
            'about': {str(name): str(value) for name, value in about.items() if isinstance(value, (str, int, float))},
            'has_draw': isinstance(read.extra.get('quibloom'), dict),
            'others': sorted(name for name in read.extra if name not in ('evrmore_asset', 'keywords', 'quibloom')),
        }
        cache.set(key, found, METADATA_KEPT_SECONDS)
    return found or None


ABOUT_LABELS = {
    'kind': 'Kind on Evrmore', 'made_for': 'What Evrmore made it for', 'use': 'What it does here', 'game': 'Game',
    'spec': 'Specification', 'specification': 'Specification', 'proof': 'Where the proof is',
}


# ---------- The page ----------

def _public(quib_id):
    found = Quib.objects.select_related('garden', 'origin', 'keeper', 'left_entry').exclude(status__in=Quib.UNPAID_STATUSES)
    return get_object_or_404(found, pk=quib_id)


def document(request, quib, found):
    """The passport as JSON. Links are whole, so that it can be read anywhere."""
    def whole(url):
        return request.build_absolute_uri(url) if url.startswith('/') else url
    return {
        'version': VERSION, 'kind': 'quib passport', 'site': request.get_host(), 'network': quib.garden.network_mode,
        'asset': quib.asset, 'name': _name(quib), 'metadata_cid': quib.metadata_cid, 'owners': found['owners'], 'raised': found['raised'],
        'chapters': [{
            'key': chapter['key'], 'title': chapter['title'],
            'stamps': [{
                'at': stamp.at.isoformat(), 'title': stamp.title, 'detail': stamp.detail,
                **({'other': {'name': stamp.other['name'], 'passport': whole(stamp.other['url'])}} if stamp.other else {}),
                'proofs': [{**{key: value for key, value in asdict(proof).items() if value}, **({'url': whole(proof.url)} if proof.url else {})}
                           for proof in stamp.proofs],
            } for stamp in chapter['stamps']],
        } for chapter in found['chapters']],
        'how': ('Each proof names where to check a stamp: a transaction on Evrmore, an asset, a document on IPFS, a deed of a town record '
                'that other sites do again, or an entry of a Quibery record. Owners are numbered, never named.'),
    }


@require_GET
def page(request, quib_id):
    quib = _public(quib_id)
    found = life(quib)
    if request.GET.get('file'):
        return JsonResponse(document(request, quib, found), json_dumps_params={'indent': 1}, headers={
            'Content-Disposition': f'inline; filename="quib-{quib.pk}-passport.json"',
        })
    name = _name(quib)
    is_egg = name == 'An egg'
    meta = None if is_egg else metadata(quib)
    return render(request, 'quibloom/passport.html', {
        'quib': quib, 'garden': quib.garden, 'name': name, 'is_egg': is_egg, 'form': 'egg' if is_egg else pet_of(quib).get('form', 'egg'),
        'rarity': '' if is_egg else rules.RARITIES[quib.rarity], 'level': None if is_egg else quib.rarity,
        'life': found, 'metadata': meta, 'about': [(ABOUT_LABELS.get(key, key.replace('_', ' ').capitalize()), value) for key, value in (meta or {}).get('about', {}).items()],
        'is_gone': quib.status in (Quib.STATUS_LEFT, Quib.STATUS_BURNED), 'metadata_url': ipfs_url(quib.metadata_cid) if quib.metadata_cid else '',
    })
