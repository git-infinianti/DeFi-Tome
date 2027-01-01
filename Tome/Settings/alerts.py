"""Emails to staff when something needs a person: stuck payments and trades, or scheduled jobs and backups that stopped.

Two programs run the checks, so that either one notices when the other stops:
- the background worker (`run_lightning`, or the thread that `runserver` and public_site.py start), every 15 minutes;
- deploy/jobs.py, through `manage.py check_alerts`, every 15 minutes.
Both can run at once. The Alert table makes sure each problem is emailed once, then again only every
ALERT_REPEAT_HOURS while it lasts, and once more when it is over. All news of one check goes in one email.

The checks only read. They never send coins or change a payment.
"""
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import Alert

logger = logging.getLogger(__name__)

CHECK_EVERY = timedelta(minutes=15)
# Give the jobs time to report after a start, and keep short-lived processes such as tests from emailing.
FIRST_CHECK_AFTER = timedelta(minutes=5)
# The jobs note what they did after every job, and wait two minutes between rounds.
JOBS_SILENT_AFTER = timedelta(minutes=30)
JOBS_NEVER_REPORTED_AFTER = timedelta(minutes=30)
FAILURES_IN_A_ROW = 3
NODE_WAIT = timedelta(hours=1)
# A daily backup, with time to spare.
BACKUP_LATE_AFTER = timedelta(hours=26)
WORKER_STOPPED_AFTER = timedelta(minutes=10)
# A problem is over once it has not been seen for this long, so that one that comes and goes is not emailed each time.
CLEAR_AFTER = timedelta(minutes=30)
EXAMPLES = 3

_started = time.monotonic()
_last_check = None


@dataclass(frozen=True)
class Problem:
    key: str
    message: str


# ---------- Checks ----------

def _when(moment):
    return f'{moment.astimezone(UTC):%Y-%m-%d %H:%M} UTC' if moment else 'an unknown time'


def _stuck(key, rows, age_field, what, since_words):
    """One problem for all rows of a kind, naming the oldest few, so that a hundred stuck rows send one email."""
    count = rows.count()
    if not count:
        return None
    examples = []
    for row in rows.order_by(age_field, 'pk')[:EXAMPLES]:
        network = getattr(row, 'network_mode', '')
        examples.append(f'#{row.pk}{" on " + network if network else ""} since {_when(getattr(row, age_field))}')
    noun = what[0] if count == 1 else what[1]
    return Problem(key, f'{count} {noun} {since_words} (oldest: {"; ".join(examples)}).')


def stuck_items(now=None):
    """Payments and trades that have waited too long, and those that wait for a person whatever their age."""
    now = now or timezone.now()
    cutoff = now - timedelta(minutes=settings.ALERT_STUCK_MINUTES)
    minutes = f'over {settings.ALERT_STUCK_MINUTES} minutes'
    checks = []

    def swaps():
        from DeFi.models import SwapOffer
        rows = SwapOffer.objects.filter(status='settling').filter(
            Q(settlement_started_at__lte=cutoff) | Q(settlement_started_at=None, updated_at__lte=cutoff)
        )
        return _stuck('stuck:swaps', rows, 'updated_at', ('swap has', 'swaps have'),
                      f'been settling for {minutes}. See "Stuck swaps" in the operator runbook')

    def market_fills():
        from Listings.models import MarketFillSettlement
        rows = MarketFillSettlement.objects.filter(
            status__in=MarketFillSettlement.OPEN_STATUSES, created_at__lte=cutoff,
        )
        return _stuck('stuck:market-fills', rows, 'created_at', ('order fill has', 'order fills have'),
                      f'had no outcome for {minutes}. See "Uncertain orders" in the operator runbook')

    def lightning_sales():
        from Lightning.models import LightningSale
        moving = (LightningSale.SENDING, LightningSale.SETTLING, LightningSale.REFUNDING, LightningSale.CANCELLING)
        rows = LightningSale.objects.filter(status__in=moving, updated_at__lte=cutoff)
        return _stuck('stuck:lightning-sales', rows, 'updated_at', ('Lightning sale has', 'Lightning sales have'),
                      f'been moving money for {minutes} without finishing')

    def lightning_attention():
        from Lightning.models import LightningSale
        rows = LightningSale.objects.filter(status=LightningSale.ATTENTION)
        return _stuck('attention:lightning-sales', rows, 'updated_at', ('Lightning sale needs', 'Lightning sales need'),
                      'a person: the item is gone but the payment could not be accepted')

    def lightning_purchases():
        from Lightning.models import LightningPurchase
        rows = LightningPurchase.objects.filter(status=LightningPurchase.COLLECTING, updated_at__lte=cutoff)
        return _stuck('stuck:lightning-purchases', rows, 'updated_at',
                      ('Lightning purchase has', 'Lightning purchases have'), f'been collecting for {minutes}')

    def payouts():
        from Lightning.models import Payout
        rows = Payout.objects.filter(status__in=Payout.OPEN_STATUSES, created_at__lte=cutoff)
        return _stuck('stuck:payouts', rows, 'created_at', ('payout to a seller has', 'payouts to sellers have'),
                      f'been on the way for {minutes}')

    def mints():
        from Listings.models import UniqueAssetMintRequest
        rows = UniqueAssetMintRequest.objects.filter(
            status__in=(UniqueAssetMintRequest.STATUS_PENDING, UniqueAssetMintRequest.STATUS_BROADCAST),
            created_at__lte=cutoff,
        )
        return _stuck('stuck:mints', rows, 'created_at', ('asset mint has', 'asset mints have'),
                      f'not been confirmed for {minutes}')

    def transactions():
        from Chain.models import ChainAction
        rows = ChainAction.objects.filter(status__in=ChainAction.OPEN_STATUSES, created_at__lte=cutoff)
        # The key stays as it was, so that a problem that was already emailed is not emailed again.
        return _stuck('stuck:practice', rows, 'created_at',
                      ('transaction of the Counting House or a game has', 'transactions of the Counting House or the games have'),
                      f'not been confirmed for {minutes}')

    def poker_hands():
        from Listings.models import DecPokerHand
        rows = DecPokerHand.objects.filter(settlement_status=DecPokerHand.SETTLEMENT_STATUS_RECONCILIATION_REQUIRED)
        return _stuck('attention:poker-hands', rows, 'created_at', ('poker hand needs', 'poker hands need'),
                      'a person to check its payment (reconciliation_required)')

    def channel_issues():
        from API.models import ChannelReconciliationIssue as Issue
        rows = Issue.objects.filter(
            status=Issue.STATUS_OPEN, severity__in=(Issue.SEVERITY_ERROR, Issue.SEVERITY_CRITICAL),
        )
        return _stuck('attention:channel-issues', rows, 'created_at',
                      ('channel reconciliation issue is', 'channel reconciliation issues are'),
                      'open in the admin')

    checks = [swaps, market_fills, lightning_sales, lightning_attention, lightning_purchases, payouts, mints,
              transactions, poker_hands, channel_issues]
    problems = []
    for check in checks:
        try:
            problem = check()
        except Exception:
            # A table that changed shape must not stop the other checks.
            logger.exception('Alerts: the %s check failed.', check.__name__)
            continue
        if problem:
            problems.append(problem)
    return problems


def jobs_status_path():
    if settings.JOBS_STATUS_FILE:
        return Path(settings.JOBS_STATUS_FILE)
    return Path(settings.DATABASES['default']['NAME']).parent / 'jobs-status.json'


def read_jobs_status(path=None):
    """What deploy/jobs.py last wrote down, or None when there is nothing to read."""
    path = path or jobs_status_path()
    try:
        status = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) else None


def _moment(text):
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if timezone.is_aware(moment) else moment.replace(tzinfo=UTC)


def jobs_and_backups(now=None, status=None, uptime=None):
    """Whether the scheduled jobs and the daily backup still run, from what the jobs wrote down."""
    now = now or timezone.now()
    status = read_jobs_status() if status is None else status
    uptime = timedelta(seconds=time.monotonic() - _started) if uptime is None else uptime
    if not status:
        if uptime < JOBS_NEVER_REPORTED_AFTER:
            return []
        return [Problem('jobs:silent', (
            f'The scheduled jobs have not reported at all ({jobs_status_path()} is missing). Games, refunds, payments '
            'and backups wait until they run. See "Scheduled jobs" in the operator runbook.'
        ))]
    heartbeat = _moment(status.get('heartbeat_at'))
    if heartbeat is None or now - heartbeat > JOBS_SILENT_AFTER:
        return [Problem('jobs:silent', (
            f'The scheduled jobs have not reported since {_when(heartbeat)}. Games, refunds, payments and backups wait '
            'until they run again. See "Scheduled jobs" in the operator runbook.'
        ))]

    problems = []
    for name, job in sorted((status.get('jobs') or {}).items()):
        if not isinstance(job, dict) or job.get('failures_in_a_row', 0) < FAILURES_IN_A_ROW:
            continue
        problems.append(Problem(f'jobs:failing:{name}'[:120], (
            f'The job "{name}" has failed {job["failures_in_a_row"]} times in a row, last at '
            f'{_when(_moment(job.get("last_run_at")))}; it last worked at {_when(_moment(job.get("last_ok_at")))}. '
            f'Its last words: {job.get("line") or "(none)"}'
        )))

    from .networks import site_network
    network = site_network()
    waiting = (status.get('waiting') or {}).get(network)
    since = _moment(waiting.get('since')) if isinstance(waiting, dict) else None
    if since and now - since > NODE_WAIT:
        problems.append(Problem(f'jobs:node:{network}', (
            f'The {network} node has not been ready since {_when(since)}, so none of the {network} jobs run: swaps, '
            f'orders and games there wait. The node said: {waiting.get("reason") or "(nothing)"}'
        )))

    backup = status.get('backup') or {}
    ok_at, failed_at = _moment(backup.get('ok_at')), _moment(backup.get('failed_at'))
    started = _moment(status.get('started_at'))
    if failed_at and (not ok_at or failed_at > ok_at):
        problems.append(Problem('backups:failing', (
            f'The daily backup failed at {_when(failed_at)}: {backup.get("error") or "(no reason given)"}. The last '
            f'good one was made at {_when(ok_at)}.'
        )))
    elif ok_at and now - ok_at > BACKUP_LATE_AFTER:
        problems.append(Problem('backups:late', f'No backup has been made since {_when(ok_at)}.'))
    elif not ok_at and started and now - started > timedelta(hours=1):
        problems.append(Problem('backups:late', f'The jobs have run since {_when(started)} without making a backup.'))
    return problems


def background_worker(now=None):
    """Whether the worker that moves Lightning sales, shared swaps and offers along has stopped."""
    from Lightning.models import WorkerState
    now = now or timezone.now()
    state = WorkerState.objects.filter(name='main').first()
    # No row: the worker never ran here, which site_status already reports.
    if state is None or state.held_until is None or now - state.held_until < WORKER_STOPPED_AFTER:
        return []
    return [Problem('worker:stopped', (
        f'The background worker (run_lightning) has not run since {_when(state.held_until)}. Lightning sales, shared '
        'swaps and ended offers wait until it does.'
    ))]


def sending_paused(now=None):
    """Every staff member hears when sending is paused, and again when it is over, so nobody forgets it."""
    from .pause import current
    pause = current()
    if pause is None or not pause.is_paused:
        return []
    who = f' by {pause.changed_by.username}' if pause.changed_by else ''
    why = f': {pause.reason}' if pause.reason else ''
    return [Problem('sending:paused', (
        f'Sending to the network has been paused{who} since {_when(pause.changed_at)}{why}. Swaps, payouts and '
        'other transactions wait until an admin starts it again in Settings.'
    ))]


def lending_prices(now=None):
    """Open loans of the Counting House whose coins have too few current price reports.

    Without a price nobody can pay off an unsafe loan or borrow, and lenders lose what its locked coins stop covering.
    Only the site's own records are read, not the node.
    """
    from Chain.chain import EVR
    from Chain.models import ChainAction
    from Frontier.house.models import Loan
    from Frontier.house.prices import live_reports, sources_needed
    from Tome.rpc_client import using_network_mode

    by_network = {}
    rows = Loan.objects.filter(status=Loan.STATUS_ACTIVE, open_action__status=ChainAction.STATUS_CONFIRMED)
    for network, *coins in rows.values_list('market__network_mode', 'market__coin', 'collateral_coin'):
        by_network.setdefault(network, []).append(set(coins) - {EVR})
    problems = []
    for network, loans in sorted(by_network.items()):
        with using_network_mode(network):
            reported, needed = live_reports(), sources_needed()
        missing = sorted({coin for coins in loans for coin in coins if len(reported.get(coin, ())) < needed})
        if not missing:
            continue
        count = sum(1 for coins in loans if coins & set(missing))
        noun = 'open loan uses' if count == 1 else 'open loans use'
        problems.append(Problem(f'lending:prices:{network}', (
            f'{count} {noun} coins on {network} that have fewer than {needed} current price report'
            f'{"" if needed == 1 else "s"}: {", ".join(missing)}. Until someone reports them, nobody can pay off '
            'an unsafe loan. See "Prices for lending" in the operator runbook.'
        )))
    return problems


def frontier_loan_prices(now=None):
    """Quib Frontier loans secured by goods that have no price in their town.

    While a good has no price, nothing happens to the loans it is part of (Frontier/lodge.py): none can get into trouble,
    so the savings may lose what the goods stop covering. Only the site's own records are read, not the node.
    """
    from Frontier import watch
    from Frontier.models import Account, Land, Loan

    problems = []
    running = Loan.objects.filter(status__in=Loan.RUNNING, land__status=Land.STATUS_OPEN).select_related('land')
    by_land = {}
    for loan in running:
        by_land.setdefault(loan.land, set()).add(loan.owner)
    for land, owners in sorted(by_land.items(), key=lambda item: item[0].pk):
        pledges = Account.objects.filter(land=land, owner__in=owners, sats__gt=0).values_list('owner', 'unit')
        goods = {}
        for owner, good in pledges:
            goods.setdefault(good, set()).add(owner)
        missing = sorted(good for good in goods if watch.held_price(land, good) is None)
        if not missing:
            continue
        count = len(set().union(*(goods[good] for good in missing)))
        noun = 'running loan is' if count == 1 else 'running loans are'
        problems.append(Problem(f'frontier:prices:{land.pk}', (
            f'{count} {noun} secured by goods with no price in the Quib Frontier town {land.title} (#{land.pk}, '
            f'{land.network_mode}): {", ".join(missing)}. Until its market has a price again, none of them can get into trouble, '
            'and the town savings may lose what the goods no longer cover.'
        )))
    return problems


def find_problems(now=None):
    now = now or timezone.now()
    problems = []
    for check in (stuck_items, jobs_and_backups, background_worker, lending_prices, frontier_loan_prices, sending_paused):
        try:
            problems.extend(check(now))
        except Exception:
            logger.exception('Alerts: the %s check failed.', check.__name__)
    return problems


# ---------- Telling staff ----------

def recipients():
    if settings.ALERT_EMAILS:
        return list(settings.ALERT_EMAILS)
    addresses = User.objects.filter(is_active=True).filter(Q(is_staff=True) | Q(is_superuser=True)).exclude(
        email='',
    ).order_by('pk').values_list('email', flat=True)
    return list(dict.fromkeys(addresses))


def _site_name():
    from urllib.parse import urlsplit
    return urlsplit(settings.PUBLIC_SITE_URL).hostname or 'DeFi Tome'


def _email(new, reminders, cleared, addresses):
    parts = []
    if new:
        parts.append('New:\n' + '\n'.join(f'- {alert.message}' for alert in new))
    if reminders:
        parts.append('Still going on:\n' + '\n'.join(
            f'- {alert.message} (first seen {_when(alert.first_seen_at)})' for alert in reminders
        ))
    if cleared:
        parts.append('Over now:\n' + '\n'.join(f'- {alert.message}' for alert in cleared))
    open_count = len(new) + len(reminders)
    if open_count:
        subject = f'[{_site_name()}] {open_count} problem{"" if open_count == 1 else "s"} need{"s" if open_count == 1 else ""} attention'
    else:
        subject = f'[{_site_name()}] All clear'
    footer = [f'You get this because you are staff on {_site_name()}.']
    if settings.PUBLIC_SITE_URL:
        footer.append(f'All alerts: {settings.PUBLIC_SITE_URL.rstrip("/")}/admin/Settings/alert/')
    footer.append(f'A problem that lasts is mentioned again every {settings.ALERT_REPEAT_HOURS} hours.')
    body = '\n\n'.join(parts + ['\n'.join(footer)])
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, addresses, fail_silently=False)


def notify(problems, now=None, send=True):
    """Bring the Alert table up to date with what the checks found, and email what is new, still there, or over.

    Returns (new, reminders, cleared) as lists of Alert rows. With send=False nothing is recorded or sent.
    """
    now = now or timezone.now()
    repeat = timedelta(hours=settings.ALERT_REPEAT_HOURS)
    addresses = recipients() if send else []
    new, reminders, cleared = [], [], []
    seen = set()
    for problem in problems:
        seen.add(problem.key)
        if not send:
            continue
        try:
            with transaction.atomic():
                alert, created = Alert.objects.get_or_create(key=problem.key, defaults={
                    'message': problem.message, 'first_seen_at': now, 'last_seen_at': now,
                })
        except IntegrityError:
            # The other program made it a moment ago.
            alert, created = Alert.objects.get(key=problem.key), False
        if not created:
            if not alert.active:
                # Back again: only one of the two programs switches it on, and that one tells staff.
                if not Alert.objects.filter(pk=alert.pk, active=False).update(
                    active=True, message=problem.message, first_seen_at=now, last_seen_at=now, last_emailed_at=None,
                    cleared_at=None,
                ):
                    continue
                alert.refresh_from_db()
            else:
                Alert.objects.filter(pk=alert.pk).update(message=problem.message, last_seen_at=now)
                alert.message, alert.last_seen_at = problem.message, now
        if not addresses:
            continue
        due = alert.last_emailed_at is None or now - alert.last_emailed_at >= repeat
        # Whoever changes last_emailed_at first sends it, so the other program never emails the same thing.
        if due and Alert.objects.filter(pk=alert.pk, last_emailed_at=alert.last_emailed_at).update(
            last_emailed_at=now,
        ):
            (new if alert.last_emailed_at is None else reminders).append(alert)

    if send:
        gone = Alert.objects.filter(active=True, last_seen_at__lt=now - CLEAR_AFTER).exclude(key__in=seen)
        for alert in gone:
            if Alert.objects.filter(pk=alert.pk, active=True).update(active=False, cleared_at=now):
                # Only what staff were told about is worth an "over now".
                if alert.last_emailed_at and addresses:
                    cleared.append(alert)

    if addresses and (new or reminders or cleared):
        try:
            _email(new, reminders, cleared, addresses)
        except Exception:
            logger.exception('Alerts: the email to staff could not be sent; the next check tries again.')
            for alert in new + reminders:
                # Give the claim back, so that the next check sends it.
                Alert.objects.filter(pk=alert.pk, last_emailed_at=now).update(last_emailed_at=alert.last_emailed_at)
            return [], [], []
        for alert in new + reminders:
            Alert.objects.filter(pk=alert.pk).update(emails_sent=alert.emails_sent + 1)
    elif send and problems and not addresses:
        logger.warning('Alerts: %d problem(s) found, but no staff member has an email address and ALERT_EMAILS is '
                       'empty, so nobody was told.', len(problems))
    return new, reminders, cleared


def check(now=None):
    """Look for trouble and email staff about it. Returns what was found and what was sent."""
    if not settings.ALERTS_ENABLED:
        return [], ([], [], [])
    problems = find_problems(now)
    return problems, notify(problems, now)


def check_soon():
    """For a loop that goes round every few seconds: check every 15 minutes, starting a few minutes after a start."""
    global _last_check
    moment = time.monotonic()
    if moment - _started < FIRST_CHECK_AFTER.total_seconds():
        return
    if _last_check is not None and moment - _last_check < CHECK_EVERY.total_seconds():
        return
    _last_check = moment
    check()
