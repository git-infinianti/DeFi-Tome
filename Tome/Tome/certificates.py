"""Certificate authorities for a Python that has none, such as the one from python.org on a Mac."""
import os
import ssl

import certifi


def ensure_authorities():
    """Let every checked connection, email included, use certifi's list if Python finds no list of its own."""
    if not ssl.create_default_context().cert_store_stats()['x509_ca']:
        # A folder of certificates is only read when needed, so it counts as none here. It stays in use.
        os.environ.setdefault('SSL_CERT_FILE', certifi.where())
