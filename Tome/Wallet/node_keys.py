"""Import wallet keys into the operator's own Evrmore node."""

import logging

from Tome.rpc_client import RPC, RPC_ENDPOINT_LOCAL, get_active_rpc_endpoint_mode


logger = logging.getLogger(__name__)


def import_key_to_node(wif, address):
    """Best-effort import of a key into the local node wallet; return whether it was imported.

    Transactions are signed with explicitly supplied keys, so a missing import must not
    block the caller. Public endpoints are never contacted, and the node label holds only
    the public address.
    """
    if get_active_rpc_endpoint_mode() != RPC_ENDPOINT_LOCAL:
        return False
    try:
        RPC.importprivkey(wif, f'defitome-{address}', False)
    except Exception as exc:
        logger.warning('Local node did not import the key for %s (%s).', address, type(exc).__name__)
        return False
    return True
