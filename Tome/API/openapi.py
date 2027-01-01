"""The stable part of the external API, described as OpenAPI 3.1.

Only what is listed here is promised to keep working within version 1. Everything else under /api/v1/ is
locked and answers 403 (see LOCKED). tests_openapi.py checks that every route is one or the other, and that
the views answer in the shapes described here. How versions change is in .github/docs/API.md.
"""
from django.conf import settings

from .limits import MAX_NAME_LENGTH, MAX_PAGE

VERSION = '1.1.0'
# The major version, also sent as the API-Version header of every answer under /api/v1/.
MAJOR = '1'

# Routes that stay for older links but only ever answer 403. They are not part of the promise.
LOCKED = (
    'contracts_list', 'contract_detail', 'contract_interact', 'asset_issue', 'asset_transfer', 'nft_mint',
    'send_message', 'view_messages', 'view_channels', 'create_channel_console_asset', 'scan_channel_console_assets',
)


def _error(description):
    return {'description': description, 'content': {'application/json': {'schema': {'$ref': '#/components/schemas/Error'}}}}


def _ok(description, properties, required=None):
    schema = {
        'type': 'object',
        'properties': {'success': {'const': True}, **properties},
        'required': ['success', *(required or properties)],
    }
    return {'description': description, 'content': {'application/json': {'schema': schema}}}


def _query(name, description, schema):
    return {'name': name, 'in': 'query', 'required': False, 'description': description, 'schema': schema}


def _path(name, description, schema=None):
    return {'name': name, 'in': 'path', 'required': True, 'description': description, 'schema': schema or {'type': 'string', 'maxLength': MAX_NAME_LENGTH}}


PUBLIC_ERRORS = {
    '400': _error('A query parameter is wrong. The error says which.'),
    '429': {
        **_error('Too many requests from this address this minute.'),
        'headers': {'Retry-After': {'description': 'Seconds to wait.', 'schema': {'type': 'integer'}}},
    },
    '500': _error('The node could not answer. Try again later.'),
}
ANY = {}
ADDRESS = _path('address', 'An Evrmore address.')


def _get(operation_id, summary, ok, parameters=(), errors=PUBLIC_ERRORS, tag='Chain'):
    return {'get': {
        'operationId': operation_id, 'summary': summary, 'tags': [tag], 'parameters': list(parameters),
        'responses': {'200': ok, **errors},
    }}


def document():
    """The OpenAPI document. Paths are relative to the server URL, which ends in /api/v1."""
    public = settings.API_PUBLIC_REQUESTS_PER_MINUTE
    keyed = settings.API_KEYED_REQUESTS_PER_MINUTE
    return {
        'openapi': '3.1.0',
        'info': {
            'title': 'DeFi Tome API',
            'version': VERSION,
            'description': (
                'Read-only access to the chain through this site\'s own Evrmore node, and a short list of allowed '
                f'node commands for API key holders. Open endpoints allow {public} requests a minute from each '
                f'address, keyed ones {keyed}. Pages hold at most {MAX_PAGE} results. Every error answers '
                '{"success": false, "error": "..."}.'
            ),
        },
        'servers': [{'url': '/api/v1'}],
        'components': {
            'securitySchemes': {
                'bearer': {'type': 'http', 'scheme': 'bearer', 'description': 'An API key from Settings > API keys.'},
                'header': {'type': 'apiKey', 'in': 'header', 'name': 'X-API-Key'},
            },
            'schemas': {
                'Error': {
                    'type': 'object',
                    'properties': {'success': {'const': False}, 'error': {'type': 'string'}},
                    'required': ['success', 'error'],
                },
            },
        },
        'paths': {
            '/info/': _get('info', 'API version and the chain the node follows', _ok('The API and the chain.', {
                'api_version': {'type': 'string'},
                'blockchain': {'type': 'object', 'properties': {
                    'chain': {'type': 'string'}, 'blocks': {'type': 'integer'}, 'difficulty': {'type': 'number'},
                }},
                'endpoints': {'type': 'object'},
            }), tag='About'),
            '/openapi.json': {'get': {
                'operationId': 'openapi', 'summary': 'This document', 'tags': ['About'], 'parameters': [],
                'responses': {'200': {'description': 'The OpenAPI document.', 'content': {'application/json': {'schema': ANY}}}, '429': PUBLIC_ERRORS['429']},
            }},
            '/rpc/procedures/': _get('rpc_procedures', 'Node commands that API keys may run, by category', _ok(
                'The allowed commands.', {'catalog': {'type': 'array', 'items': {'type': 'object', 'properties': {
                    'category': {'type': 'string'}, 'procedures': {'type': 'array', 'items': {'type': 'string'}},
                }}}},
            ), errors={}, tag='Node commands'),
            '/rpc/execute/': {'post': {
                'operationId': 'rpc_execute', 'summary': 'Run one allowed node command', 'tags': ['Node commands'],
                'security': [{'bearer': []}, {'header': []}],
                'requestBody': {'required': True, 'content': {'application/json': {'schema': {
                    'type': 'object',
                    'properties': {'procedure': {'type': 'string'}, 'params': {'type': 'array'}},
                    'required': ['procedure'],
                }}}},
                'responses': {
                    '200': _ok('What the node answered.', {'procedure': {'type': 'string'}, 'result': ANY}),
                    '400': _error('The body is not JSON, or params is not an array.'),
                    '401': _error('No API key, or one that is not active.'),
                    '403': _error('The command is not allowed through the API.'),
                    '429': PUBLIC_ERRORS['429'],
                    '500': PUBLIC_ERRORS['500'],
                },
            }},
            '/assets/': _get('assets', 'Assets on the chain, a page at a time', _ok('A page of assets.', {
                'assets': ANY,
                'pagination': {'type': 'object', 'properties': {'count': {'type': 'integer'}, 'start': {'type': 'integer'}}},
            }), parameters=(
                _query('asset', 'A name, or a name ending in * for all that start with it.', {'type': 'string', 'default': '*', 'maxLength': MAX_NAME_LENGTH}),
                _query('verbose', 'true for each asset\'s details.', {'type': 'string', 'enum': ['true', 'false'], 'default': 'false'}),
                _query('count', 'Results on the page.', {'type': 'integer', 'minimum': 1, 'maximum': MAX_PAGE, 'default': 50}),
                _query('start', 'How many results to skip.', {'type': 'integer', 'minimum': 0, 'default': 0}),
            ), tag='Assets'),
            '/assets/{asset_name}/': _get('asset', 'One asset, with its IPFS metadata when it has some', _ok('The asset.', {
                'asset': {'type': 'object'},
                'metadata': {'type': 'object', 'properties': {
                    'ipfs_cid': {'type': 'string'}, 'fields': {'type': 'object'}, 'extra': {'type': 'object'},
                    'problems': {'type': 'array', 'items': {'type': 'string'}}, 'error': {'type': 'string'},
                }},
            }, required=['asset']), parameters=(_path('asset_name', 'The asset\'s name.'),), tag='Assets'),
            '/blockchain/info/': _get('blockchain_info', 'What the node knows about the chain', _ok(
                'The node\'s getblockchaininfo answer.', {'blockchain': {'type': 'object'}},
            )),
            '/blockchain/block/{block_hash}/': _get('block', 'One block', _ok('The block.', {'block': ANY}), parameters=(
                _path('block_hash', 'The block\'s hash.', {'type': 'string', 'pattern': '^[0-9a-fA-F]{64}$'}),
                _query('verbosity', '0 for raw hex, 1 with transaction ids, 2 with whole transactions.', {'type': 'integer', 'minimum': 0, 'maximum': 2, 'default': 1}),
            )),
            '/blockchain/address/{address}/balance/': _get('address_balance', 'What an address holds', _ok(
                'The balance.', {'address': {'type': 'string'}, 'balance': ANY},
            ), parameters=(ADDRESS,)),
            '/blockchain/address/{address}/transactions/': _get('address_transactions', 'Transaction ids of an address', _ok(
                'The transaction ids, oldest first.', {'address': {'type': 'string'}, 'transactions': {'type': 'array', 'items': {'type': 'string'}}},
            ), parameters=(
                ADDRESS,
                _query('start', 'The first block height.', {'type': 'integer', 'minimum': 0}),
                _query('end', 'The last block height, not before start.', {'type': 'integer', 'minimum': 0}),
            )),
            '/blockchain/address/{address}/utxos/': _get('address_utxos', 'Unspent outputs of an address', _ok(
                'The unspent outputs.', {'address': {'type': 'string'}, 'utxos': {'type': 'array', 'items': {'type': 'object'}}},
            ), parameters=(ADDRESS,)),
        },
    }
