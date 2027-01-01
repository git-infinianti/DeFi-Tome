"""Every kind of Evrmore asset, what Evrmore made it for, and what the quib games use it for.

The quib games (Quibloom and Quib Frontier, with the Counting House, the night district and the Quib Exchange in it) are
where DeFi Tome shows what Evrmore can do. This is the one list of that. The page "Evrmore in the quib games"
(Chain/page.py) and .github/docs/QUIB_ASSETS.md are made from it, and finish() puts the right part of it into the
metadata of every asset that the games make, so a wallet or explorer anywhere can read what the asset is for.

A test (Chain/tests_asset_guide.py) fails when a game stores metadata without finish(), or when Evrmore gets a kind of
asset that is missing here.
"""
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.conf import settings

from Media.asset_metadata import SPEC_FIELDS, build_asset_metadata, read_asset_metadata

from .chain import CHANGE_COST, ISSUE_COSTS, TAG_COST, to_amount

SPEC = 'Evrmore Metadata Specification'
# The key of the part of the metadata that says what the asset is. Evrmore ignores fields that the spec does not name.
BLOCK = 'evrmore_asset'
QUIBLOOM, FRONTIER = 'Quibloom', 'Quib Frontier'


@dataclass(frozen=True)
class Kind:
    key: str
    title: str          # what the site calls it
    evrmore: str        # what Evrmore calls it
    looks_like: str
    made_for: str       # what Evrmore built it for, in plain words
    costs: str
    uses: tuple         # ((game, what it is used for there), ...)
    spec_type: str = ''  # the "type" field of its metadata, when the asset has metadata of its own


def _evr(sats):
    return f'{to_amount(sats).normalize():f} EVR'


KINDS = (
    Kind(
        'main', 'Main asset', 'Main asset', 'ROOT',
        'The name of a project. Whoever holds its owner token can make more of it and make assets under it, so everything '
        'under the name provably comes from the same owner.',
        f'{_evr(ISSUE_COSTS["main"][1])}, which Evrmore destroys.',
        ((FRONTIER, 'The Counting House. Every coin, share, receipt, certificate and channel of the games is made under it, so '
                    'anyone can check where it comes from.'),),
        'Tokens',
    ),
    Kind(
        'sub', 'Coin of a game or company', 'Sub asset', 'ROOT/NAME',
        'A coin or product of a project. Only the owner of the name above can make it, which proves whose it is.',
        f'{_evr(ISSUE_COSTS["sub"][1])}, which Evrmore destroys.',
        ((QUIBLOOM, 'The coin of each game, that players earn by caring and pay upkeep with.'),
         (FRONTIER, 'The goods of each town, shares of savings pools, lending receipts, and the coins of companies on the '
                    'Quib Exchange.')),
        'Tokens',
    ),
    Kind(
        'unique', 'One-of-a-kind item', 'Unique asset', 'ROOT#TAG',
        'Something that exists once: a collectible, a ticket, a certificate. It can never be split or copied.',
        f'{_evr(ISSUE_COSTS["unique"][1])}, which Evrmore destroys.',
        ((QUIBLOOM, 'Every quib, with its picture and the record of its draw.'),
         (FRONTIER, 'Runes, savings certificates, loan tickets, and the trophies of the night district.')),
        'Game item',
    ),
    Kind(
        'owner', 'Owner token', 'Owner (administrator) token', 'NAME!',
        'Control of an asset: whoever holds it can make more, change its metadata, make assets under it and post news for it.',
        'Comes free with its asset.',
        ((QUIBLOOM, 'The site holds that of a game coin made here, so only a game that runs short can make more.'),
         (FRONTIER, 'The founder of a company on the Quib Exchange keeps the one of its coin, so a takeover never takes the coin.')),
    ),
    Kind(
        'channel', 'Channel', 'Message channel', 'ROOT~NAME',
        'Messages from the owner of an asset. A message is an IPFS document that goes with a transfer of the channel, and can '
        'say when it stops being true.',
        f'{_evr(ISSUE_COSTS["channel"][1])}, which Evrmore destroys.',
        ((FRONTIER, 'The price channels of the Counting House. Each price says when it runs out, so nobody lends on an old one.'),),
        'Messages',
    ),
    Kind(
        'qualifier', 'Badge', 'Qualifier', '#NAME',
        'A mark on an address, such as a membership or a check that was passed. It can\'t be sold, moved or copied, and every '
        'wallet can read it.',
        f'{_evr(ISSUE_COSTS["qualifier"][1])} to make it and {_evr(TAG_COST)} for each address it goes on, which Evrmore destroys.',
        ((QUIBLOOM, 'Keeper\'s marks: proof on Evrmore that somebody looked after quibs well for months.'),
         (FRONTIER, 'Guild badges, that show which addresses belong to a guild.')),
        'Access',
    ),
    Kind(
        'sub_qualifier', 'Level of a badge', 'Sub-qualifier', '#NAME/#LEVEL',
        'A badge under a badge, for levels or groups that one authority hands out. Who has it also passes every rule that '
        'asks for the badge above.',
        f'{_evr(ISSUE_COSTS["sub_qualifier"][1])}, which Evrmore destroys.',
        ((QUIBLOOM, 'The three levels of the keeper\'s mark, for 90, 180 and 365 days of good care.'),),
        'Access',
    ),
    Kind(
        'restricted', 'Members-only coin', 'Restricted asset', '$NAME',
        'A coin that Evrmore only lets addresses hold whose badges fit its rule. Made for coins that may only go to people '
        'who passed a check.',
        f'{_evr(ISSUE_COSTS["restricted"][1])} to make it and {_evr(ISSUE_COSTS["reissue_restricted"][1])} each time more '
        'is made, which Evrmore destroys.',
        ((FRONTIER, 'Coins of a guild, that only addresses with the guild\'s badge can receive.'),),
        'Tokens',
    ),
    Kind(
        'freeze', 'Freezing', 'Freezing an address or a whole restricted asset', '(a change to $NAME)',
        'The owner of a members-only coin can stop it at one address, or everywhere, and let it go again.',
        'Only the network fee.',
        ((FRONTIER, 'A guild leader can freeze the guild\'s coin at the address of somebody who left the guild, never at that '
                    'of a member.'),),
    ),
    Kind(
        'reissue', 'Making more', 'Reissue', '(a change to NAME)',
        'Making more of a coin that was left reissuable, or changing its metadata. It can also be closed for good.',
        f'{_evr(ISSUE_COSTS["reissue"][1])}, or {_evr(CHANGE_COST)} for a change that makes no more once tolls are active, '
        'which Evrmore destroys.',
        ((QUIBLOOM, 'A game whose coin runs out makes more, and the rules of the game go into its metadata.'),
         (FRONTIER, 'A company on the Quib Exchange changes the details of its coin.')),
    ),
    Kind(
        'burn', 'Destroying', 'Sending to a burn address', '(a transfer)',
        'An asset sent to a burn address is gone for good, which anyone can check. Every new asset also destroys EVR.',
        'Only the network fee.',
        ((QUIBLOOM, 'A quib that leaves, or that its player rerolls, and the share of purchases that a game destroys.'),
         (FRONTIER, 'A rune that comes into a town to be used.')),
    ),
    Kind(
        'toll', 'Creator earnings', 'Toll (Evrmore 2.0)', '(part of an asset)',
        'An amount of EVR that goes to the creator each time the asset is sent. Set when the asset is made; nobody can change '
        'it later. Whoever sends pays it.',
        'Nothing to set it up. Only on networks where Evrmore 2.0 is active.',
        ((FRONTIER, 'A rune taken out to a wallet pays the owner of the artisan quib that made it, each time it changes hands.'),),
    ),
    Kind(
        'message', 'Note on a transfer', 'Transfer message', '(part of a transfer)',
        'An IPFS document that goes with a transfer, optionally with a time when it runs out.',
        'Only the network fee.',
        ((QUIBLOOM, 'The proof of every payout and of every keeper\'s mark, and the saved stats of a quib that leaves the game.'),
         (FRONTIER, 'The statement of goods that leave a town, and prices that run out.')),
    ),
)
BY_KEY = {kind.key: kind for kind in KINDS}
# Kinds that are assets of their own, with metadata. The others are things done to assets.
ASSETS = ('main', 'sub', 'unique', 'channel', 'qualifier', 'sub_qualifier', 'restricted')


def site_name():
    return urlsplit(getattr(settings, 'PUBLIC_SITE_URL', '') or '').hostname or 'DeFi Tome'


def finish(metadata, kind, use, *, game, proof='', strict=True):
    """The metadata of an asset that a quib game makes, complete: who issued it, how to find it, and what it is for.

    metadata: what build_asset_metadata gave, with any record of the game next to it.
    use: what this asset does in the game, in one or two plain sentences.
    proof: where the proof in this metadata is and how it is checked, when there is one.

    Strict like build_asset_metadata: a missing name is a mistake of the game, and a missing description becomes `use`.
    strict=False is for metadata that is already on the network and only gets new numbers, such as a coin that a game
    makes more of: what its creator left out stays out.
    """
    if kind not in ASSETS:
        raise ValueError(f'{kind} is not a kind of asset.')
    if not str(use or '').strip():
        raise ValueError('Say what the asset is used for.')
    about = BY_KEY[kind]
    fields = {key: value for key, value in metadata.items() if key in SPEC_FIELDS}
    if strict and not fields.get('name'):
        raise ValueError('The metadata of a game asset needs a name.')
    if strict and not fields.get('description'):
        # Whoever made it left the description out: what the game uses it for says it plainly.
        fields['description'] = str(use).strip()
    fields.setdefault('type', about.spec_type)
    fields.setdefault('issuer', f'{game} on {site_name()}')
    words = [word.strip() for word in str(fields.get('keywords') or '').split(',') if word.strip()]
    for word in ('evrmore', about.evrmore.lower(), game.lower()):
        if word not in (known.lower() for known in words):
            words.append(word)
    fields['keywords'] = ', '.join(words)
    symbol = fields.pop('symbol', '')
    if strict:
        fields = build_asset_metadata(symbol, fields)
    else:
        # What is on the network already stays readable: a field that breaks the spec is left out, not refused.
        fields = dict(read_asset_metadata({'symbol': symbol, **fields}, symbol).fields)
    block = {
        'type': about.evrmore, 'made_for': about.made_for, 'used_here_for': str(use).strip(), 'game': game, 'spec': SPEC,
    }
    if proof:
        block['proof'] = proof
    extra = {key: value for key, value in metadata.items() if key not in SPEC_FIELDS and key != BLOCK}
    return {**fields, **extra, BLOCK: block}


def rows():
    """The table of the page and the guide: one row for each kind."""
    return [{
        'kind': kind, 'quibloom': [use for game, use in kind.uses if game == QUIBLOOM],
        'frontier': [use for game, use in kind.uses if game == FRONTIER],
    } for kind in KINDS]
