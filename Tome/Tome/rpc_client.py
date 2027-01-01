"""Evrmore RPC routing to the operator's own nodes, one for each network."""

import logging
import threading
from contextlib import contextmanager

from django.conf import settings as django_settings
from evrmore_rpc import EvrmoreClient
import requests


logger = logging.getLogger(__name__)

NETWORK_MAINNET = 'mainnet'
NETWORK_TESTNET = 'testnet'
_thread_local = threading.local()

# RPC methods that submit, or cause the node wallet to submit, a transaction.
BROADCAST_RPC_METHODS = frozenset({
    'addtagtoaddress',
    'bumpfee',
    'distributereward',
    'freezeaddress',
    'freezerestrictedasset',
    'issue',
    'issuequalifierasset',
    'issuerestrictedasset',
    'issueunique',
    'reissue',
    'reissuerestrictedasset',
    'removetagfromaddress',
    'sendfrom',
    'sendfromaddress',
    'sendmany',
    'sendmessage',
    'sendrawtransaction',
    'sendtoaddress',
    'transfer',
    'transferfromaddress',
    'transferfromaddresses',
    'transferqualifier',
    'unfreezeaddress',
    'unfreezerestrictedasset',
})


class BroadcastBlockedError(Exception):
    """Raised when an operator setting forbids submitting transactions."""


def assert_broadcast_allowed(method_name, network_mode):
    """Apply the operator broadcast gates to transaction-submitting calls."""
    if str(method_name).lower() not in BROADCAST_RPC_METHODS:
        return
    if getattr(django_settings, 'CHAIN_BROADCAST_PAUSED', False):
        raise BroadcastBlockedError(
            'Transaction broadcasting is paused by the operator (CHAIN_BROADCAST_PAUSED).'
        )
    if network_mode == NETWORK_MAINNET and not getattr(django_settings, 'MAINNET_BROADCAST_ENABLED', False):
        raise BroadcastBlockedError(
            'Sending real coins is switched off on this site (MAINNET_BROADCAST_ENABLED=False in .env).'
        )
    # The admin's switch in Settings, which needs no restart.
    from Settings.pause import blocked_reason
    reason = blocked_reason()
    if reason:
        raise BroadcastBlockedError(reason)


def normalize_network_mode(network_mode):
    normalized = str(network_mode or '').strip().lower()
    if normalized == NETWORK_MAINNET:
        return NETWORK_MAINNET
    return NETWORK_TESTNET


def set_active_network_mode(network_mode):
    _thread_local.network_mode = normalize_network_mode(network_mode)


def get_active_network_mode():
    """The network of this thread. Work that didn't choose one never touches real coins."""
    return normalize_network_mode(getattr(_thread_local, 'network_mode', NETWORK_TESTNET))


def clear_active_network_mode():
    if hasattr(_thread_local, 'network_mode'):
        delattr(_thread_local, 'network_mode')


@contextmanager
def using_network_mode(network_mode):
    previous_mode = get_active_network_mode()
    set_active_network_mode(network_mode)
    try:
        yield get_active_network_mode()
    finally:
        set_active_network_mode(previous_mode)


class RoutedEvrmoreClient:
    """Proxy client that sends each RPC call to the node of the active network."""

    def __init__(self):
        self._clients = {}

    def __getattr__(self, method_name):
        def _wrapped(*args, **kwargs):
            return self._call_node(method_name, *args, **kwargs)

        return _wrapped

    def _call_node(self, method_name, *args, **kwargs):
        network_mode = get_active_network_mode()
        assert_broadcast_allowed(method_name, network_mode)
        method = getattr(self._get_node_client(network_mode), method_name, None)
        if method is None:
            raise AttributeError(f'RPC method {method_name!r} is unavailable.')
        try:
            return method(*args, **kwargs)
        except Exception as exc:
            logger.warning(
                'RPC call failed. network=%s method=%s error=%s',
                network_mode,
                method_name,
                str(exc),
            )
            raise

    def _get_node_client(self, network_mode):
        if network_mode in self._clients:
            return self._clients[network_mode]

        timeout = getattr(django_settings, 'RPC_TIMEOUT_SECONDS', 10)
        default_datadir = getattr(django_settings, 'RPC_DATADIR', '/tmp/evrmore')

        if network_mode == NETWORK_MAINNET:
            datadir = getattr(django_settings, 'RPC_MAINNET_DATADIR', default_datadir)
            testnet = False
            rpcuser = getattr(django_settings, 'RPC_MAINNET_USER', None)
            rpcpassword = getattr(django_settings, 'RPC_MAINNET_PASSWORD', None)
            rpcport = getattr(django_settings, 'RPC_MAINNET_PORT', None)
            rpchost = getattr(django_settings, 'RPC_MAINNET_HOST', None)
            rpcscheme = getattr(django_settings, 'RPC_MAINNET_SCHEME', 'http')
            rpcpath = getattr(django_settings, 'RPC_MAINNET_PATH', '/')
            rpcurl = getattr(django_settings, 'RPC_MAINNET_URL', None)
        else:
            datadir = getattr(django_settings, 'RPC_TESTNET_DATADIR', default_datadir)
            testnet = True
            rpcuser = getattr(django_settings, 'RPC_TESTNET_USER', None)
            rpcpassword = getattr(django_settings, 'RPC_TESTNET_PASSWORD', None)
            rpcport = getattr(django_settings, 'RPC_TESTNET_PORT', None)
            rpchost = getattr(django_settings, 'RPC_TESTNET_HOST', None)
            rpcscheme = getattr(django_settings, 'RPC_TESTNET_SCHEME', 'http')
            rpcpath = getattr(django_settings, 'RPC_TESTNET_PATH', '/')
            rpcurl = getattr(django_settings, 'RPC_TESTNET_URL', None)

        if rpcurl or rpchost:
            url = str(rpcurl).strip() if rpcurl else None
            if not url:
                host = str(rpchost).strip()
                path = str(rpcpath or '/').strip() or '/'
                if not path.startswith('/'):
                    path = f'/{path}'
                if rpcport is not None:
                    url = f"{rpcscheme}://{host}:{int(rpcport)}{path}"
                else:
                    url = f"{rpcscheme}://{host}{path}"

            client = AuthRpcClient(
                url=url,
                timeout=timeout,
                username=rpcuser,
                password=rpcpassword,
            )
            self._clients[network_mode] = client
            return client

        kwargs = {
            'datadir': datadir,
            'testnet': testnet,
            'timeout': timeout,
        }

        if rpcuser:
            kwargs['rpcuser'] = rpcuser
        if rpcpassword:
            kwargs['rpcpassword'] = rpcpassword
        if rpcport is not None:
            kwargs['rpcport'] = int(rpcport)

        client = EvrmoreClient(**kwargs)
        self._clients[network_mode] = client
        return client


class AuthRpcClient:
    """JSON-RPC client for the Evrmore node at a configured address."""

    def __init__(self, url, timeout=10, username=None, password=None):
        normalized_url = str(url).strip()
        if not normalized_url:
            raise ValueError('RPC URL is required for AuthRpcClient.')
        self.url = normalized_url.rstrip('/')
        self.timeout = timeout
        self.auth = (username, password) if username or password else None

    def __getattr__(self, method_name):
        def _call(*args, **kwargs):
            params = list(args)
            if kwargs:
                params.append(kwargs)

            payload = {
                'jsonrpc': '1.0',
                'id': 'defitome-local-rpc',
                'method': method_name,
                'params': params,
            }

            response = requests.post(
                self.url,
                json=payload,
                timeout=self.timeout,
                auth=self.auth,
            )

            body = response.json()
            if body.get('error'):
                raise Exception(str(body['error']))
            response.raise_for_status()
            return body.get('result')

        return _call


RPC = RoutedEvrmoreClient()


def get_current_network_mode():
    return get_active_network_mode()
