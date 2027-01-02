"""Run the scheduled jobs from the operator runbook, one at a time, and daily backups.

In Docker this is a program of its own. Without Docker, runserver and public_site.py start it beside the site.
"""
import json
import os
import sqlite3
import subprocess
import sys
import threading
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
    (['refresh_chain'], 5 * MINUTE),
    (['refresh_asset_values'], 10 * MINUTE),
    (['pay_welcome_gifts'], 5 * MINUTE),
    (['reconcile_unique_mint_requests'], 5 * MINUTE),
    (['purge_expired_swap_offers'], 60 * MINUTE),
    (['reconcile_channel', '--channel', 'tome0808_swapflow'], 15 * MINUTE),
    (['reconcile_dec_channel'], 15 * MINUTE),
]
# The subscriber never runs commands. It only wakes the existing serial
# scheduler, and never uses notification hashes as payment evidence.
EVENT_MIN_SECONDS = 30
IDLE_SECONDS = 2 * MINUTE
TX_HINT, BLOCK_HINT, CATCHUP_HINT = 1, 2, 4
EVENT_COMMANDS = {'refresh_chain'}
BLOCK_COMMANDS = EVENT_COMMANDS | {
    'reconcile_swap_settlements', 'reconcile_market_fills', 'reconcile_unique_mint_requests',
}


def notification_endpoints(enabled=None, testnet=None, mainnet=None):
    """Explicitly enabled, separate private node subscriptions; disabled by default."""
    if enabled is None:
        enabled = os.environ.get('CHAIN_ZMQ_ENABLED', '')
    if str(enabled).strip().lower() not in ('true', '1', 'yes', 'on'):
        return {}
    values = {
        'testnet': os.environ.get('CHAIN_ZMQ_TESTNET_URL', '') if testnet is None else testnet,
        'mainnet': os.environ.get('CHAIN_ZMQ_MAINNET_URL', '') if mainnet is None else mainnet,
    }
    found = {}
    for network, value in values.items():
        endpoint = str(value or '').strip()
        if endpoint:
            if endpoint.startswith(('tcp://', 'ipc://')) and not any(c.isspace() for c in endpoint):
                found[network] = endpoint
            else:
                log(f'ZMQ: invalid {network} endpoint, using scheduled RPC checks.')
    # A socket is bound to one network; never infer which chain from the hash.
    if len(found) == 2 and found['testnet'] == found['mainnet']:
        log('ZMQ: both network endpoints are the same, using scheduled RPC checks.')
        return {}
    return found


class ChainHints:
    """Bounded, network-separated notification hints, coalesced by a condition.

    Core v1.1/v2.0.0test publish topic, 32-byte hash and 4-byte LE sequence
    per notifier. The subscriber never performs RPC or touches the database.
    """

    def __init__(self, endpoints, *, interval=EVENT_MIN_SECONDS, context=None):
        self.endpoints = dict(endpoints)
        self.interval = interval
        self.context = context  # optional shared inproc context for tests
        self.condition = threading.Condition()
        self.stopped = threading.Event()
        self.pending, self.next_allowed, self.sequences = {}, {}, {}
        self.thread = None

    def note(self, network, flag):
        if network not in self.endpoints:
            return
        with self.condition:
            before = self.pending.get(network, 0)
            self.pending[network] = before | flag
            if before != self.pending[network]:
                self.condition.notify()

    def reconnect(self, network):
        # PUB/SUB may lose notifications while a connection is down, or
        # before a new subscription takes effect. Ask RPC for current state.
        for key in tuple(self.sequences):
            if key[0] == network:
                self.sequences.pop(key, None)
        self.note(network, CATCHUP_HINT)

    def receive(self, network, frames):
        if network not in self.endpoints or not isinstance(frames, (list, tuple)) or len(frames) != 3 or not all(isinstance(frame, bytes) for frame in frames):
            return False
        topic, payload, sequence = frames
        if topic not in (b'hashtx', b'hashblock') or len(payload) != 32 or len(sequence) != 4:
            return False
        number = int.from_bytes(sequence, 'little')
        key = network, topic
        previous = self.sequences.get(key)
        if previous == (number, payload):
            return True  # duplicate notification
        self.sequences[key] = number, payload
        flag = TX_HINT if topic == b'hashtx' else BLOCK_HINT
        # Sequence numbers are per topic, restart at zero and wrap at 2^32.
        if previous is None or number != ((previous[0] + 1) & 0xffffffff):
            flag |= CATCHUP_HINT
        self.note(network, flag)
        return True

    def _take_due(self, now):
        due = {network: flag for network, flag in self.pending.items()
               if now >= self.next_allowed.get(network, 0)}
        for network in due:
            self.pending.pop(network, None)
            self.next_allowed[network] = now + self.interval
        return due

    def take_due(self, now):
        with self.condition:
            return self._take_due(now)

    def retry(self, network):
        # A node that is not ready should not get a health check on every
        # incoming transaction while it is catching up or disconnected.
        with self.condition:
            self.pending[network] = self.pending.get(network, 0) | CATCHUP_HINT
            self.next_allowed[network] = time.monotonic() + IDLE_SECONDS
            self.condition.notify()

    def wait_until(self, deadline):
        """Return early for a coalesced event; otherwise the periodic deadline."""
        with self.condition:
            while not self.stopped.is_set():
                now = time.monotonic()
                due = self._take_due(now)
                if due or now >= deadline:
                    return due
                ready_at = min((self.next_allowed.get(n, now) for n in self.pending), default=deadline)
                self.condition.wait(max(0, min(deadline, ready_at) - now))
        return {}

    def start(self):
        if self.endpoints and self.thread is None:
            self.thread = threading.Thread(target=self._listen, name='chain-hints', daemon=True)
            self.thread.start()

    def close(self):
        self.stopped.set()
        with self.condition:
            self.condition.notify_all()
        if self.thread:
            self.thread.join(2)

    def _listen(self):
        # pyzmq is needed only when this optional facility is turned on.
        try:
            import zmq
            from zmq.utils.monitor import recv_monitor_message
        except ImportError:
            log('ZMQ: pyzmq unavailable; scheduled RPC checks continue.')
            return
        context = self.context or zmq.Context()
        poller, subscribers, monitors = zmq.Poller(), {}, {}
        try:
            for network, endpoint in self.endpoints.items():
                socket = context.socket(zmq.SUB)
                try:
                    socket.setsockopt(zmq.LINGER, 0)
                    socket.setsockopt(zmq.RCVHWM, 256)
                    socket.setsockopt(zmq.MAXMSGSIZE, 64)
                    socket.setsockopt(zmq.SUBSCRIBE, b'hashtx')
                    socket.setsockopt(zmq.SUBSCRIBE, b'hashblock')
                    monitor = socket.get_monitor_socket(events=zmq.EVENT_CONNECTED | zmq.EVENT_DISCONNECTED)
                    monitors[monitor] = network
                    poller.register(monitor, zmq.POLLIN)
                    socket.connect(endpoint)
                    subscribers[socket] = network
                    poller.register(socket, zmq.POLLIN)
                except zmq.ZMQError:
                    socket.close()
                    log(f'ZMQ: could not subscribe to {network}; scheduled RPC checks continue.')
            if not subscribers:
                return
            while not self.stopped.is_set():
                for socket, events in poller.poll(250):
                    if not events & zmq.POLLIN:
                        continue
                    try:
                        if socket in monitors:
                            event = recv_monitor_message(socket, flags=zmq.NOBLOCK)['event']
                            if event in (zmq.EVENT_CONNECTED, zmq.EVENT_DISCONNECTED):
                                self.reconnect(monitors[socket])
                        elif socket in subscribers:
                            # Keep at most three frames in Python, even for an
                            # invalid multipart notification.
                            frames = []
                            for i in range(3):
                                frames.append(socket.recv(zmq.NOBLOCK))
                                if not socket.getsockopt(zmq.RCVMORE):
                                    self.receive(subscribers[socket], frames)
                                    break
                            else:
                                while socket.getsockopt(zmq.RCVMORE):
                                    socket.recv(zmq.NOBLOCK)
                    except zmq.Again:
                        continue
        except zmq.ZMQError:
            log('ZMQ: subscriber stopped; scheduled RPC checks continue.')
        finally:
            for socket in subscribers:
                socket.close()
            for socket in monitors:
                socket.close(linger=0)
            if self.context is None:
                context.term()


# These work out the network of each record by themselves.
SHARED_JOBS = [
    (['refresh_quibloom'], 5 * MINUTE),
    (['refresh_lucky'], 5 * MINUTE),
    (['refresh_frontier'], 5 * MINUTE),
    (['refresh_exchange'], 5 * MINUTE),
]
# These need no node. check_alerts emails staff when payments are stuck or these jobs or the backups stop.
ALWAYS_JOBS = [
    (['refresh_evr_price'], 10 * MINUTE),
    (['check_alerts'], 15 * MINUTE),
]
DATABASES = [
    Path('/data/db.sqlite3'),
    Path('/data/evrmore_auth.sqlite3'),
    Path('/bot-data/wallet.db'),
]
BACKUPS = Path('/backups')
KEEP_DAYS = 14
MANAGE = Path(__file__).resolve().parent.parent / 'Tome' / 'manage.py'
log_file = None
# What the jobs last did, for the site's alerts (Tome/Settings/alerts.py). It sits beside the site's database, which
# the site can read in Docker too, where the jobs are a program of their own. JOBS_STATUS_FILE puts it elsewhere.
STATUS_NAME = 'jobs-status.json'
status = {}


def now_text():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def status_path():
    return Path(os.environ.get('JOBS_STATUS_FILE') or DATABASES[0].parent / STATUS_NAME)


def save_status(**changes):
    """Write down what has just happened. A note that can't be written waits for the next one."""
    status.update(changes, heartbeat_at=now_text())
    path = status_path()
    partial = path.with_name(path.name + '.partial')
    try:
        partial.write_text(json.dumps(status, indent=1), encoding='utf-8')
        # On Windows this fails while the site reads the file; the next note replaces it.
        partial.replace(path)
    except OSError:
        pass


def log(message):
    print(f'{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} {message}', file=log_file, flush=True)


def manage(*command):
    """Run a manage.py command; return whether it worked and its last line of output."""
    try:
        result = subprocess.run(
            [sys.executable, MANAGE.name, *command], cwd=MANAGE.parent, capture_output=True, text=True, timeout=600,
            stdin=subprocess.DEVNULL
        )
    except subprocess.TimeoutExpired:
        return False, 'stopped after 10 minutes'
    lines = (result.stdout if result.returncode == 0 else result.stderr).strip().splitlines()
    return result.returncode == 0, lines[-1] if lines else ''


def back_up(databases=None, folder=None):
    """Copy each database into today's folder and drop folders older than KEEP_DAYS."""
    folder = folder or BACKUPS
    today = folder / f'{datetime.now(timezone.utc):%Y-%m-%d}'
    folder.mkdir(parents=True, exist_ok=True)
    # These hold people's wallets, so only the owner of the site may read them.
    today.mkdir(mode=0o700, exist_ok=True)
    copied = []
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
        copied.append(source)
        log(f'backed up {source.name}')
    dated = sorted(path for path in folder.glob('????-??-??') if path.is_dir())
    for old in dated[:-KEEP_DAYS]:
        for file in old.iterdir():
            file.unlink()
        old.rmdir()
    return copied


def back_up_if_due():
    if (BACKUPS / f'{datetime.now(timezone.utc):%Y-%m-%d}' / DATABASES[0].name).exists():
        if not (status.get('backup') or {}).get('ok_at'):
            save_status(backup={'ok_at': now_text(), 'failed_at': None, 'error': ''})
        return
    try:
        copied = back_up()
    except (OSError, sqlite3.Error) as exc:
        log(f'BACKUP FAILED: {exc}')
        save_status(backup={**status.get('backup', {}), 'failed_at': now_text(), 'error': str(exc)[:300]})
        return
    if DATABASES[0] in copied:
        save_status(backup={'ok_at': now_text(), 'failed_at': None, 'error': ''})
    else:
        # The main database was not where it should be, so there is nothing worth keeping.
        error = f'{DATABASES[0]} was not found'
        log(f'BACKUP FAILED: {error}')
        save_status(backup={**status.get('backup', {}), 'failed_at': now_text(), 'error': error})


def run_due(jobs, next_run, *options, last_run=None, expedite=False):
    """Run the jobs whose time has come."""
    for command, interval in jobs:
        key = (*command, *options)
        now = time.monotonic()
        if expedite:
            if last_run is None or now < last_run.get(key, -EVENT_MIN_SECONDS) + EVENT_MIN_SECONDS:
                continue
        elif now < next_run.get(key, 0):
            continue
        next_run[key] = now + interval
        if last_run is not None:
            last_run[key] = now
        worked, line = manage(*command, *options)
        # Until the swap or poker channel exists there is nothing to reconcile.
        outcome = 'ok' if worked else 'skipped' if 'No active' in line else 'FAILED'
        name = " ".join([command[0], *options[1:]])
        log(f'{name}: {outcome}. {line}')
        record = status.setdefault('jobs', {}).get(name, {})
        failed = outcome == 'FAILED'
        status['jobs'][name] = {
            'last_run_at': now_text(),
            'outcome': outcome,
            'line': line[:300],
            'failures_in_a_row': record.get('failures_in_a_row', 0) + 1 if failed else 0,
            'last_ok_at': record.get('last_ok_at') if failed else now_text(),
        }
        save_status()


def start_beside_site(databases, backups, log_path, *, zmq_endpoints=None):
    """Run the jobs for as long as this process runs. What they do is written to log_path."""
    global BACKUPS, DATABASES, log_file
    BACKUPS, DATABASES = Path(backups), [Path(database) for database in databases]
    descriptor = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    log_file = open(descriptor, 'w', encoding='utf-8')
    thread = threading.Thread(target=keep_running, args=(zmq_endpoints,), name='jobs', daemon=True)
    thread.start()
    return thread


def keep_running(zmq_endpoints=None):
    while True:
        try:
            main(zmq_endpoints)
        except Exception as exc:
            log(f'THE JOBS STOPPED, and start again: {exc!r}')
            time.sleep(MINUTE)


def _network_ready(network, waiting, *, strict=False):
    options = ('--check-network',) if strict else ()
    synced, reason = manage('site_status', '--synced', '--network', network, *options)
    if synced:
        waiting.discard(network)
        status['waiting'].pop(network, None)
    elif network not in waiting:
        # Said once: a site that never uses one of the networks has no node for it.
        waiting.add(network)
        status['waiting'][network] = {'since': now_text(), 'reason': reason[:300]}
        log(f'waiting for the {network} node: {reason}')
    return synced


def reconcile_round(next_run, last_run, waiting, hints, events, *, periodic):
    """One serial scheduler iteration, with the same RPC checks for every wake."""
    ready = []
    for network in NETWORKS:
        flag = events.get(network, 0)
        if not periodic and not flag:
            continue
        strict = bool(hints and network in hints.endpoints)
        if not _network_ready(network, waiting, strict=strict):
            if flag and hints:
                hints.retry(network)
            continue
        ready.append(network)
        if periodic:
            run_due(CHAIN_JOBS, next_run, '--network', network, last_run=last_run)
        if flag:
            if flag & (BLOCK_HINT | CATCHUP_HINT):
                commands = BLOCK_COMMANDS
                # Opaque, network-specific revision for opt-in wallet pages.
                # RPC verified the node is ready, but hashes were never used.
                status.setdefault('chain_events', {})[network] = {
                    'revision': str(time.time_ns()), 'checked_at': now_text(),
                }
            else:
                commands = EVENT_COMMANDS
            run_due(
                [(command, interval) for command, interval in CHAIN_JOBS if command[0] in commands],
                next_run, '--network', network, last_run=last_run, expedite=True,
            )
    save_status()
    if periodic:
        if ready:
            run_due(SHARED_JOBS, next_run)
        run_due(ALWAYS_JOBS, next_run)


def main(zmq_endpoints=None):
    next_run, last_run, waiting = {}, {}, set()
    endpoints = notification_endpoints() if zmq_endpoints is None else zmq_endpoints
    hints = ChainHints(endpoints) if endpoints else None
    log('started')
    status.clear()
    save_status(started_at=now_text(), jobs={}, waiting={}, chain_events={})
    if hints:
        hints.start()
    try:
        back_up_if_due()
        save_status()
        periodic_at = time.monotonic() + IDLE_SECONDS
        if hints:
            # Preserve the existing warm-up while a restarted node discovers
            # peers/headers, even when a connection notification arrives early.
            time.sleep(IDLE_SECONDS)
        while True:
            # The existing periodic pass still runs even when every ZMQ
            # message is missing. Only selected chain checks may run early.
            if hints:
                events = hints.wait_until(periodic_at)
            else:
                time.sleep(IDLE_SECONDS)
                events = {}
            periodic = not hints or time.monotonic() >= periodic_at
            reconcile_round(next_run, last_run, waiting, hints, events, periodic=periodic)
            if periodic:
                back_up_if_due()
                save_status()
                periodic_at = time.monotonic() + IDLE_SECONDS
    finally:
        if hints:
            hints.close()


if __name__ == '__main__':
    if sys.argv[1:] == ['backup']:
        back_up()
    else:
        main()
