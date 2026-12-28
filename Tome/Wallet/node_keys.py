"""Import wallet keys into the operator's own Evrmore node."""

import logging

from Tome.rpc_client import RPC


logger = logging.getLogger(__name__)


def import_key_to_node(wif, address):
    """Best-effort import of a key into the node wallet; return whether it was imported.

    Transactions are signed with explicitly supplied keys, so a missing import must not
    block the caller. The node label holds only the public address.
    """
    try:
        RPC.importprivkey(wif, f'defitome-{address}', False)
    except Exception as exc:
        logger.warning('The node did not import the key for %s (%s).', address, type(exc).__name__)
        return False
    return True
