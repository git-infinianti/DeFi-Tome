#!/usr/bin/env python3
"""Serve this copy of DeFi Tome, without Docker, at a public address behind a tunnel.

    python scripts/public_site.py example.com

`manage.py runserver` with debug on must not be public: error pages show settings, and the
built-in development secrets are in the public repository, so anyone could forge a sign-in.
This script replaces them in .env once, keeps existing wallets readable, and then serves the
site on http://localhost:8000 for a tunnel on the same computer. Run it again to restart.
"""

import os
import re
import secrets
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOME = ROOT / 'Tome'
ENV_FILE = ROOT / '.env'
HOST_PATTERN = re.compile(r'(?=.{4,253}$)([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}')


def manage(*command, **environment):
    """Run a manage.py command and return its output; stop here if it fails."""
    result = subprocess.run(
        [sys.executable, 'manage.py', *command],
        cwd=TOME, env={**os.environ, **environment}, stdout=subprocess.PIPE, text=True,
    )
    if result.returncode:
        sys.exit(f'"manage.py {command[0]}" failed, so the site was not started. See the message above.')
    return result.stdout.strip()


def read_settings(text):
    """Return the NAME=value lines of an .env file. A later line wins."""
    values = {}
    for line in text.splitlines():
        name, separator, value = line.strip().partition('=')
        if separator and not name.startswith('#'):
            values[name.strip()] = value.strip().strip('\'"')
    return values


def write_settings(text, changes):
    """Replace or add settings, leaving every other line as it is."""
    remaining = dict(changes)
    lines = []
    for line in text.splitlines():
        name = line.partition('=')[0].strip()
        if name in changes:
            if name in remaining:
                lines.append(f'{name}={remaining.pop(name)}')
            continue
        lines.append(line)
    if remaining:
        lines += ['', '# Added by scripts/public_site.py']
        lines += [f'{name}={value}' for name, value in remaining.items()]
    return '\n'.join(lines) + '\n'


def public_settings(current, host, wallet_key):
    """Return the settings a public copy needs. wallet_key is the one wallets use now."""
    changes = {
        'DJANGO_DEBUG': 'False',
        'DJANGO_ALLOWED_HOSTS': f'{host},localhost,127.0.0.1',
        'DJANGO_CSRF_TRUSTED_ORIGINS': f'https://{host}',
        'DJANGO_SECURE_COOKIES': 'True',
        'DJANGO_TRUST_PROXY_SSL_HEADER': 'True',
    }
    for name in ('DJANGO_SECRET_KEY', 'EVRMORE_AUTH_JWT_SECRET'):
        if not current.get(name):
            changes[name] = secrets.token_urlsafe(50)
    if not current.get('WALLET_ENCRYPTION_KEYS'):
        from cryptography.fernet import Fernet

        # The new key encrypts from now on. The old one stays, so older backups still open.
        changes['WALLET_ENCRYPTION_KEYS'] = f'{Fernet.generate_key().decode()},{wallet_key}'
    return changes


def back_up(database, folder):
    folder.mkdir(parents=True)
    folder.chmod(0o700)
    if ENV_FILE.exists():
        (folder / 'env').write_bytes(ENV_FILE.read_bytes())
    if database.exists():
        with (
            closing(sqlite3.connect(database, timeout=30)) as live,
            closing(sqlite3.connect(folder / 'db.sqlite3')) as copy,
        ):
            live.backup(copy)


def prepare(host):
    text = ENV_FILE.read_text(encoding='utf-8') if ENV_FILE.exists() else ''
    current = read_settings(text)
    # Debug lets the app name the development key it used while no key was set.
    wallet_key, database = manage(
        'shell', '--no-imports', '-c',
        'from django.conf import settings; from Wallet.encryption import _configured_keys; '
        "print(_configured_keys()[0]); print(settings.DATABASES['default']['NAME'])",
        DJANGO_DEBUG='True',
    ).splitlines()[-2:]
    changes = public_settings(current, host, wallet_key)
    if any(current.get(name) != value for name, value in changes.items()):
        folder = ROOT / 'backups' / f'{datetime.now():%Y-%m-%d-%H%M%S}'
        back_up(Path(database), folder)
        partial = ENV_FILE.with_name('.env.partial')
        partial.write_text(write_settings(text, changes), encoding='utf-8')
        partial.chmod(0o600)
        partial.replace(ENV_FILE)
        print(f'Updated .env for https://{host}. The old .env and database are in {folder}.')
        print('Keep a copy of .env somewhere safe: without it, the wallets cannot be recovered.')
    manage('migrate', '--noinput')
    if 'WALLET_ENCRYPTION_KEYS' in changes:
        print(manage('rotate_wallet_encryption').splitlines()[-1])
    manage('collectstatic', '--noinput')


def serve(host):
    sys.path.insert(0, str(TOME))
    os.chdir(TOME)
    from waitress import serve as run

    from Tome.wsgi import application

    print(f'Serving https://{host} from http://localhost:8000. Press Control-C to stop.', flush=True)
    # Only this computer can connect. The tunnel says whether the visitor used https.
    run(application, listen='127.0.0.1:8000', threads=8, clear_untrusted_proxy_headers=False)


def main():
    host = sys.argv[1].strip().lower() if len(sys.argv) == 2 else ''
    if not HOST_PATTERN.fullmatch(host):
        sys.exit('Use: python scripts/public_site.py example.com (without https://)')
    prepare(host)
    serve(host)


if __name__ == '__main__':
    main()
