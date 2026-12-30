"""Run the scheduled jobs from the operator runbook, one at a time, and daily backups."""
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

MINUTE = 60
NETWORKS = ('testnet', 'mainnet')
# (command, seconds between runs). Each runs for both networks, because what was started on one
# has to be finished there after the site switches to the other.
CHAIN_JOBS = [
    (['run_poker_tables'], 2 * MINUTE),
    (['finish_dealer_hands'], 2 * MINUTE),
    (['reconcile_swap_settlements'], 5 * MINUTE),
    (['reconcile_market_fills'], 5 * MINUTE),
    (['refresh_practice'], 5 * MINUTE),
    (['reconcile_unique_mint_requests'], 5 * MINUTE),
    (['purge_expired_swap_offers'], 60 * MINUTE),
    (['reconcile_channel', '--channel', 'tome0808_swapflow'], 15 * MINUTE),
    (['reconcile_dec_channel'], 15 * MINUTE),
]
# These work out the network of each record by themselves.
SHARED_JOBS = [
    (['refresh_quibloom'], 5 * MINUTE),
]
DATABASES = [
    Path('/data/db.sqlite3'),
    Path('/data/evrmore_auth.sqlite3'),
    Path('/bot-data/wallet.db'),
]
BACKUPS = Path('/backups')
KEEP_DAYS = 14


def log(message):
    print(f'{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} {message}', flush=True)


def manage(*command):
    """Run a manage.py command; return whether it worked and its last line of output."""
    try:
        result = subprocess.run(
            [sys.executable, 'manage.py', *command], capture_output=True, text=True, timeout=600,
        )
    except subprocess.TimeoutExpired:
        return False, 'stopped after 10 minutes'
    lines = (result.stdout if result.returncode == 0 else result.stderr).strip().splitlines()
    return result.returncode == 0, lines[-1] if lines else ''


def back_up(databases=None, folder=None):
    """Copy each database into today's folder and drop folders older than KEEP_DAYS."""
    folder = folder or BACKUPS
    today = folder / f'{datetime.now(timezone.utc):%Y-%m-%d}'
    today.mkdir(parents=True, exist_ok=True)
    for source in databases or DATABASES:
        if not source.exists():
            continue
        target = today / source.name
        partial = target.with_name(target.name + '.partial')
        partial.unlink(missing_ok=True)
        with (
            closing(sqlite3.connect(f'file:{source}?mode=ro', uri=True, timeout=30)) as live,
            closing(sqlite3.connect(partial)) as copy,
        ):
            live.backup(copy)
        partial.replace(target)
        log(f'backed up {source.name}')
    dated = sorted(path for path in folder.glob('????-??-??') if path.is_dir())
    for old in dated[:-KEEP_DAYS]:
        for file in old.iterdir():
            file.unlink()
        old.rmdir()


def back_up_if_due():
    if (BACKUPS / f'{datetime.now(timezone.utc):%Y-%m-%d}' / DATABASES[0].name).exists():
        return
    try:
        back_up()
    except (OSError, sqlite3.Error) as exc:
        log(f'BACKUP FAILED: {exc}')


def run_due(jobs, next_run, *options):
    """Run the jobs whose time has come."""
    for command, interval in jobs:
        key = (*command, *options)
        if time.monotonic() < next_run.get(key, 0):
            continue
        next_run[key] = time.monotonic() + interval
        worked, line = manage(*command, *options)
        # Until the swap or poker channel exists there is nothing to reconcile.
        outcome = 'ok' if worked else 'skipped' if 'No active' in line else 'FAILED'
        log(f'{" ".join([command[0], *options[1:]])}: {outcome}. {line}')


def main():
    next_run, waiting = {}, set()
    log('started')
    while True:
        back_up_if_due()
        # A node that is behind would report finished swaps as missing.
        # Waiting first also gives a restarted node time to hear of new blocks.
        time.sleep(2 * MINUTE)
        ready = []
        for network in NETWORKS:
            synced, reason = manage('site_status', '--synced', '--network', network)
            if synced:
                waiting.discard(network)
                ready.append(network)
                run_due(CHAIN_JOBS, next_run, '--network', network)
            elif network not in waiting:
                # Said once: a site that never uses one of the networks has no node for it.
                waiting.add(network)
                log(f'waiting for the {network} node: {reason}')
        if ready:
            run_due(SHARED_JOBS, next_run)


if __name__ == '__main__':
    if sys.argv[1:] == ['backup']:
        back_up()
    else:
        main()
