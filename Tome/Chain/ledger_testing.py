"""For tests: file storage for statements of the money record that works without an IPFS node."""
from contextlib import contextmanager
from unittest.mock import patch

from base58 import b58encode

from . import ledger


def fake_cid(text):
    """A version 0 CID that stands for this statement. Not what IPFS would give, but just as fixed."""
    return b58encode(bytes.fromhex('1220' + ledger.digest(text))).decode()


@contextmanager
def fake_storage(stored=None):
    """Statements are 'stored' in the list stored, if given."""
    def store(text, _kind):
        if stored is not None:
            stored.append(text)
        return fake_cid(text)
    with patch.object(ledger, '_store', store):
        yield stored


@contextmanager
def storage_off():
    with patch.object(ledger, '_store', side_effect=ledger.StorageUnavailable('off')):
        yield
