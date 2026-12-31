import logging
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import base58
import requests
from django.db import DatabaseError

from Media.asset_metadata import build_asset_metadata, fetch_metadata_json, read_asset_metadata, store_asset_metadata
from Tome.rpc_client import get_current_network_mode

from .asset_names import normalize_asset_name
from .asset_tracking import classify_asset_type
from .models import AssetCreationRequest, TrackedAsset
from .rpc import (
    MIN_TOLL,
    BroadcastUncertain,
    _resolve_burn_address,
    _satoshis_to_evr,
    broadcast_signed_transaction,
    create_raw_asset_operation_transaction,
    sign_raw_transaction,
    test_mempool_accept_signed_transaction,
    tolls_work,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AssetKind:
    """What someone needs to know to choose a kind of asset, and what the network charges for it."""

    value: str
    label: str
    core_name: str  # What Evrmore's own wallet calls it.
    example: str
    about: str
    burn_key: str
    cost: Decimal
    parent: str = ''  # What it goes under: 'main', 'any' (main or sub) or 'label'.
    before_name: str = ''  # Goes between the parent and the typed part.
    is_common: bool = False
    has_supply: bool = True  # Otherwise there is always exactly one.
    has_units: bool = True
    max_quantity: int = 21_000_000_000

    def full_name(self, parent, typed):
        """Put a name together from the chosen parent and the part someone typed."""
        parent, typed = str(parent or '').strip(), str(typed or '').strip()
        if self.value == AssetCreationRequest.KIND_RESTRICTED:
            return f'${parent}' if parent else typed
        if self.parent:
            return f'{parent}{self.before_name}{typed.removeprefix(self.before_name)}' if parent else typed
        return f'{self.before_name}{typed.removeprefix(self.before_name)}'


# The network destroys the cost of a new asset. These amounts are Evrmore's own rules.
ASSET_KINDS = {
    kind.value: kind for kind in (
        AssetKind(
            AssetCreationRequest.KIND_MAIN, 'Coin or item', 'Main asset', 'LEMONADE',
            'A new name of your own. Start here if this is your first one.',
            'issue_asset', Decimal('500'), is_common=True,
        ),
        AssetKind(
            AssetCreationRequest.KIND_SUB, 'Version of something you made', 'Sub asset', 'LEMONADE/LARGE',
            'Goes under a main asset you own, such as a size, a season or a ticket type.',
            'issue_sub_asset', Decimal('100'), parent='main', before_name='/', is_common=True,
        ),
        AssetKind(
            AssetCreationRequest.KIND_UNIQUE, 'One-of-a-kind item', 'Unique asset (NFT)', 'LEMONADE#FIRST',
            'Only one will ever exist. Goes under an asset you own.',
            'issue_unique_asset', Decimal('5'), parent='any', before_name='#', is_common=True,
            has_supply=False, has_units=False,
        ),
        AssetKind(
            AssetCreationRequest.KIND_MESSAGING, 'News channel', 'Messaging channel', 'LEMONADE~NEWS',
            'Whoever has it can post updates about your asset, so you can let someone else do that. Goes under an asset you own.',
            'issue_msg_channel_asset', Decimal('100'), parent='any', before_name='~',
            has_supply=False, has_units=False,
        ),
        AssetKind(
            AssetCreationRequest.KIND_QUALIFIER, 'Club badge', 'Qualifier', '#MEMBER',
            'You give it to members, customers or friends. They can\'t sell it or pass it on, and it opens members-only coins.',
            'issue_qualifier_asset', Decimal('1000'), before_name='#', has_units=False, max_quantity=10,
        ),
        AssetKind(
            AssetCreationRequest.KIND_SUB_QUALIFIER, 'Badge under your badge', 'Sub qualifier', '#MEMBER/#GOLD',
            'For some of your members, such as gold members. Goes under a badge you own.',
            'issue_sub_qualifier_asset', Decimal('100'), parent='label', before_name='/#', has_units=False,
            max_quantity=10,
        ),
        AssetKind(
            AssetCreationRequest.KIND_RESTRICTED, 'Members-only coin', 'Restricted asset', '$LEMONADE',
            'Only people with the right badge can hold it, and you can freeze it. It takes the name of a main asset you own.',
            'issue_restricted_asset', Decimal('1500'), parent='main', before_name='$',
        ),
    )
}

# The kinds whose creator can earn from each transfer.
TOLL_KINDS = (AssetCreationRequest.KIND_MAIN, AssetCreationRequest.KIND_SUB, AssetCreationRequest.KIND_UNIQUE)

ASSET_NAME_PATTERN = re.compile(r'^[A-Z0-9._$/#~]+$')
# Unlike every other name, a unique asset's tag may use lower case and symbols.
UNIQUE_NAME_PATTERN = re.compile(r'^[A-Z0-9._/]+#[-A-Za-z0-9@$%&*()\[\]{}_.?:]+$')

# From src/assets/assets.cpp in Evrmore. The app writes some of these scripts itself, so it has to check them.
RESERVED_NAMES = {'EVR', 'EVER', 'EVRMORE', 'EVERMORE', 'EVRMORECOIN', 'EVERMORECOIN'}


def name_problem(asset_kind, name):
    """Say in plain words why Evrmore would refuse this name, or return an empty string."""
    kind = ASSET_KINDS[asset_kind]
    # Main and sub assets leave room for the "!" of their control token.
    longest = 30 if kind.value in (AssetCreationRequest.KIND_MAIN, AssetCreationRequest.KIND_SUB) else 31
    if len(name) > longest:
        return f'That is {len(name) - longest} too long. The whole name can have {longest} characters.'
    if kind.value == AssetCreationRequest.KIND_UNIQUE:
        above, _, tag = name.partition('#')
        if not tag:
            return 'Type a name.'
        if not re.fullmatch(r'[-A-Za-z0-9@$%&*()\[\]{}_.?:]+', tag):
            return 'Use letters, numbers and simple symbols, without spaces.'
        parts = above.split('/')
    elif kind.value == AssetCreationRequest.KIND_MESSAGING:
        above, _, tag = name.partition('~')
        if len(tag) > 12:
            return 'The channel part can have 12 characters.'
        if tag and not re.fullmatch(r'[A-Z0-9_]+', tag):
            return 'Use letters, numbers and _ only, without spaces.'
        parts = [*above.split('/'), tag]
    else:
        parts = [part.lstrip('#$') for part in name.split('/')]
    for position, part in enumerate(parts):
        if not part:
            return 'Type a name.'
        if not re.fullmatch(r'[A-Z0-9._]+', part):
            return 'Use letters, numbers, dots and _ only, without spaces.'
        if re.search(r'^[._]|[._]$|[._]{2}', part):
            return 'A dot or _ can only go between letters or numbers, one at a time.'
        if position == 0 and len(part) < 3:
            return 'Use at least 3 characters.'
        if position == 0 and part in RESERVED_NAMES:
            return 'Evrmore keeps that name for itself.'
    return ''


def control_token_name(asset_kind, asset_name):
    """The token that allows making this name: the one of the name directly above it."""
    if asset_kind == AssetCreationRequest.KIND_RESTRICTED:
        return f'{asset_name[1:]}!'
    separator = ASSET_KINDS[asset_kind].before_name
    return f'{asset_name.rpartition(separator)[0]}!'


def possible_parents(balances):
    """List what someone can create under, given the balances of their address.

    Holding a coin is not enough: only its control token, or for badges the badge itself, allows it.
    """
    parents = []
    for symbol, quantity in balances.items():
        if quantity <= 0:
            continue
        if symbol.endswith('!'):
            name = symbol[:-1]
            parents.append({
                'name': name,
                'group': 'sub' if '/' in name else 'main',
                'held': balances.get(name, Decimal('0')),
                'under': sum(1 for other in balances if re.match(re.escape(name) + r'[/#~][^!]*$', other)),
            })
        elif symbol.startswith('#') and '/' not in symbol:
            parents.append({
                'name': symbol, 'group': 'label', 'held': quantity,
                'under': sum(1 for other in balances if other.startswith(f'{symbol}/')),
            })
    return sorted(parents, key=lambda parent: (parent['group'], parent['name']))


def _positive_decimal(value, field_name, default=None):
    raw_value = default if value in (None, '') else value
    try:
        parsed = Decimal(str(raw_value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f'{field_name} must be a valid number.') from exc
    if parsed <= 0:
        raise ValueError(f'{field_name} must be greater than zero.')
    return parsed


def _normalized_asset_name(asset_kind, value):
    if asset_kind == AssetCreationRequest.KIND_UNIQUE:
        name, pattern = normalize_asset_name(value), UNIQUE_NAME_PATTERN
    else:
        name, pattern = str(value or '').strip().upper(), ASSET_NAME_PATTERN
    if not name or not pattern.fullmatch(name):
        raise ValueError('Asset name contains unsupported characters.')

    rules = {
        AssetCreationRequest.KIND_MAIN: not any(marker in name for marker in '/#~$!'),
        AssetCreationRequest.KIND_SUB: '/' in name and not name.startswith('#'),
        AssetCreationRequest.KIND_UNIQUE: '#' in name and not name.startswith('#'),
        AssetCreationRequest.KIND_MESSAGING: '~' in name,
        AssetCreationRequest.KIND_QUALIFIER: name.startswith('#') and '/' not in name,
        AssetCreationRequest.KIND_SUB_QUALIFIER: (
            name.startswith('#')
            and '/#' in name
            and name.count('/') == 1
        ),
        AssetCreationRequest.KIND_RESTRICTED: name.startswith('$') and len(name) > 1,
    }
    if not rules.get(asset_kind, False):
        raise ValueError(f'Asset name does not match the selected {asset_kind} type.')
    problem = name_problem(asset_kind, name)
    if problem:
        raise ValueError(f'{name} is not a possible name. {problem}')
    return name


def _with_toll(operation_payload, parameters):
    """Let the creator earn EVR each time this asset is sent. Only Evrmore 2.0 can do that, and it is there for good."""
    toll = parameters.get('toll')
    if toll in (None, '', '0'):
        return operation_payload
    toll = _positive_decimal(toll, 'What you earn')
    if toll != round(toll, 8) or not _satoshis_to_evr(MIN_TOLL) <= toll <= 1_000_000:
        raise ValueError(f'What you earn can be from {_satoshis_to_evr(MIN_TOLL).normalize():f} to 1,000,000 EVR, with 8 decimal places.')
    if not tolls_work():
        raise ValueError('Earning from transfers needs Evrmore 2.0, which this network does not use yet.')
    payload = operation_payload.get('issue') or operation_payload['_issue_new_asset']
    return {'_issue_new_asset': {**payload, 'toll_amount': toll, 'toll_address': parameters['toll_address']}}


def _issue_payload(asset_name, quantity, units, reissuable, ipfs_hash):
    payload = {
        'issue': {
            'asset_name': asset_name,
            'asset_quantity': float(quantity),
            'units': units,
            'reissuable': int(reissuable),
            'has_ipfs': int(bool(ipfs_hash)),
            'remintable': int(reissuable),
        }
    }
    if ipfs_hash:
        payload['issue']['ipfs_hash'] = ipfs_hash
    return payload


def _file_address(value):
    """Check a CID as Evrmore does. A bad one could be published for good on a one-of-a-kind item."""
    value = str(value or '').strip()
    if not value or re.fullmatch(r'[0-9a-fA-F]{64}', value):
        return value
    try:
        decoded = base58.b58decode(value)
    except ValueError:
        decoded = b''
    if len(decoded) != 34 or decoded[:2] != b'\x12\x20':
        raise ValueError('The file address (CID) is not valid. It has 46 characters and starts with Qm.')
    return value


def build_asset_operation(asset_kind, asset_name, parameters):
    kind = str(asset_kind or '').strip()
    if kind not in ASSET_KINDS:
        raise ValueError('Unsupported asset type.')

    name = _normalized_asset_name(kind, asset_name)
    quantity = _positive_decimal(parameters.get('quantity'), 'Quantity', default='1')
    try:
        units = int(parameters.get('units') or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError('Units must be a whole number from 0 through 8.') from exc
    if units < 0 or units > 8:
        raise ValueError('Units must be a whole number from 0 through 8.')

    if ASSET_KINDS[kind].has_supply:
        if quantity > ASSET_KINDS[kind].max_quantity:
            raise ValueError(f'You can make at most {ASSET_KINDS[kind].max_quantity:,}.')
        places = units if ASSET_KINDS[kind].has_units else 0
        if quantity != round(quantity, places):
            raise ValueError(
                f'The amount can have {places} decimal places.' if places else 'The amount must be a whole number.'
            )

    reissuable = bool(parameters.get('reissuable'))
    ipfs_hash = _file_address(parameters.get('ipfs_hash'))
    authorization_asset_name = None

    if kind == AssetCreationRequest.KIND_MAIN:
        operation_payload = _issue_payload(name, quantity, units, reissuable, ipfs_hash)
    elif kind == AssetCreationRequest.KIND_SUB:
        operation_payload = _issue_payload(name, quantity, units, reissuable, ipfs_hash)
        authorization_asset_name = control_token_name(kind, name)
    elif kind == AssetCreationRequest.KIND_MESSAGING:
        operation_payload = {
            '_issue_new_asset': {
                'asset_name': name,
                'asset_quantity': 1.0,
                'units': 0,
                'reissuable': 0,
                'has_ipfs': int(bool(ipfs_hash)),
            }
        }
        if ipfs_hash:
            operation_payload['_issue_new_asset']['ipfs_hash'] = ipfs_hash
        authorization_asset_name = control_token_name(kind, name)
        quantity, units, reissuable = Decimal('1'), 0, False
    elif kind == AssetCreationRequest.KIND_UNIQUE:
        operation_payload = {
            '_issue_new_asset': {
                'asset_name': name,
                'asset_quantity': 1.0,
                'units': 0,
                'reissuable': 0,
                'has_ipfs': int(bool(ipfs_hash)),
            }
        }
        if ipfs_hash:
            operation_payload['_issue_new_asset']['ipfs_hash'] = ipfs_hash
        authorization_asset_name = control_token_name(kind, name)
        quantity, units, reissuable = Decimal('1'), 0, False
    elif kind in {AssetCreationRequest.KIND_QUALIFIER, AssetCreationRequest.KIND_SUB_QUALIFIER}:
        operation_payload = {
            'issue_qualifier': {
                'asset_name': name,
                'asset_quantity': float(quantity),
                'has_ipfs': int(bool(ipfs_hash)),
            }
        }
        if ipfs_hash:
            operation_payload['issue_qualifier']['ipfs_hash'] = ipfs_hash
        if kind == AssetCreationRequest.KIND_SUB_QUALIFIER:
            operation_payload['issue_qualifier']['change_quantity'] = 1.0
            authorization_asset_name = name.split('/', 1)[0]
        units, reissuable = 0, False
    else:
        verifier_string = str(parameters.get('verifier_string') or '').strip()
        if not verifier_string:
            raise ValueError('Restricted assets require a verifier string.')
        operation_payload = {
            'issue_restricted': {
                'asset_name': name,
                'asset_quantity': float(quantity),
                'verifier_string': verifier_string,
                'units': units,
                'reissuable': int(reissuable),
                'has_ipfs': int(bool(ipfs_hash)),
                'owner_change_address': None,
            }
        }
        if ipfs_hash:
            operation_payload['issue_restricted']['ipfs_hash'] = ipfs_hash
        authorization_asset_name = control_token_name(kind, name)

    if kind in TOLL_KINDS:
        operation_payload = _with_toll(operation_payload, parameters)
    return {
        'asset_name': name,
        'quantity': quantity,
        'units': units,
        'reissuable': reissuable,
        'ipfs_hash': ipfs_hash,
        'operation_payload': operation_payload,
        'authorization_asset_name': authorization_asset_name,
        'authorization_change_output_required': kind != AssetCreationRequest.KIND_RESTRICTED,
        'burn_address': _resolve_burn_address(ASSET_KINDS[kind].burn_key),
        'burn_amount_evr': ASSET_KINDS[kind].cost,
    }


def check_attached_metadata(asset_name, ipfs_hash):
    """Refuse metadata that breaks the Evrmore spec, which cannot be corrected once issued.

    Returns a note for the user when the file could not be checked, since an asset
    may also point at an image or at a file this server cannot reach.
    """
    if not ipfs_hash:
        return ''
    try:
        payload = fetch_metadata_json(ipfs_hash)
    except ValueError as exc:
        return f'Metadata was not checked against the Evrmore spec. {exc}'
    problems = read_asset_metadata(payload, asset_name).problems
    if problems:
        raise ValueError(f'The attached metadata does not follow the Evrmore spec: {" ".join(problems)}')
    return ''


def _explain_failure(exc, operation):
    """Turn a failure into words for the person creating the asset, without server addresses."""
    if isinstance(exc, BroadcastUncertain):
        return BroadcastUncertain(
            'The transaction was sent, but the network has not confirmed receiving it. '
            f'Check transaction {exc.txid or "(unknown)"} before trying again.',
            txid=exc.txid,
        )
    if isinstance(exc, requests.RequestException):
        return ValueError('The Evrmore node could not be reached. Nothing was published.')
    needed = (operation or {}).get('authorization_asset_name')
    if needed and str(exc).startswith('Authorization asset input not found'):
        return ValueError(f'Your wallet does not hold {needed}, which is needed to create this name.')
    if str(exc).startswith('Insufficient EVR balance'):
        return ValueError(
            f'Your wallet does not have enough EVR. You need {operation["burn_amount_evr"]} EVR plus a small network fee.'
        )
    if 'has already been used' in str(exc):
        return ValueError(f'The name {operation["asset_name"]} is already taken. Choose another one.')
    if 'verifier' in str(exc):
        return ValueError(
            'The network did not accept the rule for who can hold it. Your own address needs the badge too, so give it '
            'to yourself first under Clubs. Or choose "Anyone" now, and change it later.'
        )
    # The node's own explanation is inside the error it returned.
    explanation = re.search(r'''['"]message['"]: (['"])(.+)\1\}''', str(exc))
    if explanation:
        return ValueError(f'The network said: {explanation.group(2)}')
    return exc


def create_asset_for_user(user, source_address, source_wif, asset_kind, asset_name,
                          parameters=None, broadcast=False, metadata=None):
    """Check a new asset against the network and, with ``broadcast``, publish it.

    metadata: details to store on IPFS and attach, instead of an ``ipfs_hash`` parameter.
    """
    network_mode = get_current_network_mode()

    parameters = dict(parameters or {})
    if parameters.get('toll'):
        parameters['toll_address'] = source_address
    else:
        parameters.pop('toll', None)
    request_record = AssetCreationRequest.objects.create(
        creator=user,
        network_mode=network_mode,
        asset_kind=str(asset_kind or ''),
        asset_name=str(asset_name or '').strip().upper() or '(invalid)',
        source_address=source_address,
        parameters=parameters,
    )

    operation = None
    try:
        operation = build_asset_operation(asset_kind, asset_name, parameters)
        request_record.asset_name = operation['asset_name']
        if metadata:
            metadata = build_asset_metadata(operation['asset_name'], metadata)
            ipfs_hash = store_asset_metadata(metadata, only_hash=True)
            operation = build_asset_operation(asset_kind, asset_name, {**parameters, 'ipfs_hash': ipfs_hash})
            metadata_note = ''
        else:
            metadata_note = check_attached_metadata(operation['asset_name'], operation['ipfs_hash'])
        request_record.parameters = {
            **parameters,
            'quantity': str(operation['quantity']),
            'units': operation['units'],
            'reissuable': operation['reissuable'],
            'ipfs_hash': operation['ipfs_hash'],
            'burn_amount_evr': str(operation['burn_amount_evr']),
        }

        raw_transaction = create_raw_asset_operation_transaction(
            from_address=source_address,
            operation_address=source_address,
            operation_payload=operation['operation_payload'],
            burn_amount_evr=operation['burn_amount_evr'],
            burn_address=operation['burn_address'],
            authorization_asset_name=operation['authorization_asset_name'],
            authorization_change_output_required=operation['authorization_change_output_required'],
        )
        signed_hex = sign_raw_transaction(raw_transaction['raw_tx'], wif_keys=[source_wif])
        acceptance = test_mempool_accept_signed_transaction(signed_hex)
        request_record.mempool_txid = str(acceptance.get('txid') or '')
        request_record.status = AssetCreationRequest.STATUS_ACCEPTED

        txid = ''
        if broadcast:
            # The details must be stored first: the asset points at them for good.
            if metadata and store_asset_metadata(metadata) != operation['ipfs_hash']:
                raise ValueError('File storage changed the details while saving them. Nothing was published.')
            txid = str(broadcast_signed_transaction(signed_hex) or '')
            request_record.broadcast_txid = txid
            request_record.status = AssetCreationRequest.STATUS_BROADCAST

        # Once it is sent, it exists. A problem here must not read as "it was not created".
        try:
            request_record.save()
            if broadcast:
                TrackedAsset.objects.update_or_create(
                    symbol=operation['asset_name'],
                    network_mode=network_mode,
                    defaults={
                        'asset_type': classify_asset_type(operation['asset_name']),
                        'total_quantity': operation['quantity'],
                        'ipfs_hash': operation['ipfs_hash'] or None,
                        'is_reissuable': operation['reissuable'],
                        'units': operation['units'],
                    },
                )
        except DatabaseError:
            if not broadcast:
                raise
            logger.exception('%s was sent in %s but could not be recorded.', operation['asset_name'], txid)
        return {
            'request': request_record,
            'asset_name': operation['asset_name'],
            'accepted_txid': request_record.mempool_txid,
            'txid': txid,
            'broadcast': bool(broadcast),
            'metadata_note': metadata_note,
            'ipfs_hash': operation['ipfs_hash'],
        }
    except Exception as exc:
        reason = _explain_failure(exc, operation)
        request_record.status = AssetCreationRequest.STATUS_FAILED
        request_record.error_message = str(reason)
        request_record.save(update_fields=('asset_name', 'parameters', 'status', 'error_message', 'updated_at'))
        if reason is exc:
            raise
        raise reason from exc
