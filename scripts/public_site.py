#!/usr/bin/env python3
"""Serve this copy of DeFi Tome, without Docker, at a public address behind a tunnel.

    python scripts/public_site.py example.com

`manage.py runserver` with debug on must not be public: error pages show settings, and the
built-in development secrets are in the public repository, so anyone could forge a sign-in.
This script adds the secrets that .env lacks, keeps existing wallets readable, and then serves
the site on http://localhost:8000 for a tunnel on the same computer. Run it again to restart.
With CLOUDFLARE_TUNNEL_TOKEN in .env, it also runs the Cloudflare tunnel until the site stops.
The public settings apply only while it runs, so `manage.py runserver` still works afterwards.
"""

import importlib.util
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOME = ROOT / 'Tome'
ENV_FILE = ROOT / '.env'
TUNNEL_LOG = ROOT / 'tunnel.log'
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


def public_settings(current, host):
    """Return the settings used while the site is served publicly. They are not saved."""
    hosts = [name.strip() for name in current.get('DJANGO_ALLOWED_HOSTS', '').split(',')]
    hosts = [name for name in hosts if name and name != '*']
    origins = [name.strip() for name in current.get('DJANGO_CSRF_TRUSTED_ORIGINS', '').split(',')]
    return {
        'DJANGO_DEBUG': 'False',
        'DJANGO_ALLOWED_HOSTS': ','.join(dict.fromkeys([host, 'localhost', '127.0.0.1', *hosts])),
        'DJANGO_CSRF_TRUSTED_ORIGINS': ','.join(dict.fromkeys([f'https://{host}', *filter(None, origins)])),
        'DJANGO_SECURE_COOKIES': 'True',
        'DJANGO_TRUST_PROXY_SSL_HEADER': 'True',
    }


def missing_secrets(current, wallet_key):
    """Return the secrets to add to .env. wallet_key is the one wallets use now."""
    changes = {
        name: secrets.token_urlsafe(50)
        for name in ('DJANGO_SECRET_KEY', 'EVRMORE_AUTH_JWT_SECRET')
        if not current.get(name)
    }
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
    changes = missing_secrets(current, wallet_key)
    if changes:
        folder = ROOT / 'backups' / f'{datetime.now():%Y-%m-%d-%H%M%S}'
        back_up(Path(database), folder)
        partial = ENV_FILE.with_name('.env.partial')
        partial.write_text(write_settings(text, changes), encoding='utf-8')
        partial.chmod(0o600)
        partial.replace(ENV_FILE)
        print(f'Added {", ".join(changes)} to .env. The old .env and database are in {folder}.')
        print('Keep a copy of .env somewhere safe: without it, the wallets cannot be recovered.')
    os.environ.update(public_settings(current, host))
    manage('migrate', '--noinput')
    if 'WALLET_ENCRYPTION_KEYS' in changes:
        print(manage('rotate_wallet_encryption').splitlines()[-1])
    manage('collectstatic', '--noinput')


def find_cloudflared():
    # Homebrew's folders are not always on PATH.
    return shutil.which('cloudflared') or next(
        (path for path in ('/opt/homebrew/bin/cloudflared', '/usr/local/bin/cloudflared') if os.access(path, os.X_OK)),
        None,
    )


class Tunnel:
    """Runs cloudflared beside the site, and starts it again if it stops.

    A cloudflared service that already runs on this computer does no harm: Cloudflare lets
    several connectors share one tunnel.
    """

    def __init__(self, program, token, host):
        self.command = [program, 'tunnel', '--no-autoupdate', 'run']
        # Passed this way, the token does not show in the list of running programs.
        self.environment = {**os.environ, 'TUNNEL_TOKEN': token}
        self.host = host
        self.process = None
        self.connected = False
        self.stopping = threading.Event()
        self.lock = threading.Lock()

    def start(self):
        print('Starting the Cloudflare tunnel...', flush=True)
        threading.Thread(target=self._keep_running, daemon=True).start()
        threading.Thread(target=self._report_if_slow, daemon=True).start()

    def stop(self):
        self.stopping.set()
        with self.lock:
            process = self.process
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()

    def _keep_running(self):
        delay = 5
        with open(TUNNEL_LOG, 'w', encoding='utf-8') as log:
            while not self.stopping.is_set():
                self.connected = False
                rejected = self._run_once(log)
                if self.stopping.is_set():
                    return
                if rejected:
                    print(
                        'The tunnel did not start: cloudflared rejects CLOUDFLARE_TUNNEL_TOKEN in .env. '
                        'Copy the token from the page of your tunnel in Cloudflare again. '
                        'The site still runs on this computer.',
                        flush=True,
                    )
                    self.stopping.set()
                    return
                if self.connected:
                    delay = 5
                print(f'The tunnel stopped. Trying again in {delay} seconds. Details: {TUNNEL_LOG}', flush=True)
                self.stopping.wait(delay)
                delay = min(delay * 2, 60)

    def _run_once(self, log):
        """Run cloudflared until it stops, and return True if it rejects the token."""
        with self.lock:
            if self.stopping.is_set():
                return False
            try:
                self.process = subprocess.Popen(
                    self.command, env=self.environment, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                )
            except OSError as error:
                log.write(f'{error}\n')
                log.flush()
                return False
        rejected = False
        for line in self.process.stdout:
            log.write(line)
            log.flush()
            if 'token is not valid' in line:
                rejected = True
            if not self.connected and 'Registered tunnel connection' in line:
                self.connected = True
                print(f'The tunnel is connected. Open https://{self.host}', flush=True)
        self.process.wait()
        return rejected

    def _report_if_slow(self):
        if not self.stopping.wait(30) and not self.connected:
            print(f'The tunnel is still not connected. Details: {TUNNEL_LOG}', flush=True)


def make_tunnel(host):
    """Return the tunnel to run beside the site, or None after saying why there is none."""
    text = ENV_FILE.read_text(encoding='utf-8') if ENV_FILE.exists() else ''
    token = read_settings(text).get('CLOUDFLARE_TUNNEL_TOKEN')
    if not token:
        print('No tunnel was started, because CLOUDFLARE_TUNNEL_TOKEN is not in .env. Start your tunnel yourself.')
        return None
    program = find_cloudflared()
    if not program:
        print(
            'No tunnel was started, because cloudflared is not installed. On a Mac, run '
            '"brew install cloudflared", then start this again.'
        )
        return None
    return Tunnel(program, token, host)


def serve(host):
    sys.path.insert(0, str(TOME))
    os.chdir(TOME)
    from waitress import serve as run

    from Tome.wsgi import application
    from Lightning.worker import start_in_background
    from Quibloom import uptime
    from Settings.jobs import start_in_background as start_jobs

    # Sales for bitcoin must go on while nobody has a page open.
    start_in_background()
    # The pets have to know that players can visit, even before anybody does.
    uptime.start()
    # Games, refunds and payments are finished, and the database is backed up every day.
    start_jobs()
    print(f'Serving https://{host} from http://localhost:8000. Press Control-C to stop.', flush=True)
    # Only this computer can connect. The tunnel says whether the visitor used https.
    tunnel = make_tunnel(host)
    # Closing the Terminal window or stopping this script must stop the tunnel too.
    for name in ('SIGTERM', 'SIGHUP'):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: sys.exit(0))
    try:
        if tunnel:
            tunnel.start()
        run(application, listen='127.0.0.1:8000', threads=8, clear_untrusted_proxy_headers=False)
    finally:
        if tunnel:
            tunnel.stop()


def missing_packages():
    return [name for name in ('django', 'cryptography', 'waitress', 'whitenoise') if not importlib.util.find_spec(name)]


def port_is_taken():
    with socket.socket() as probe:
        return probe.connect_ex(('127.0.0.1', 8000)) == 0


def main():
    host = sys.argv[1].strip().lower() if len(sys.argv) == 2 else ''
    if not HOST_PATTERN.fullmatch(host):
        sys.exit('Use: python scripts/public_site.py example.com (without https://)')
    # Check everything first, so that a failed start leaves .env and the wallets as they were.
    if missing := missing_packages():
        sys.exit(
            f'Nothing was changed. These packages are missing: {", ".join(missing)}.\n'
            f'Run this, then try again: "{sys.executable}" -m pip install -r requirements.txt'
        )
    if port_is_taken():
        sys.exit('Something already uses port 8000. Stop runserver first, then run this again.')
    prepare(host)
    serve(host)


if __name__ == '__main__':
    main()
