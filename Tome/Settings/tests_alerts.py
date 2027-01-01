import importlib.util
import json
import shutil
import sqlite3
import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from Lightning.models import Payout, WorkerState
from Chain.models import ChainAction

from . import alerts
from .models import Alert


def iso(moment):
    return moment.isoformat(timespec='seconds')


def healthy_status(now, **changes):
    status = {
        'started_at': iso(now - timedelta(days=2)),
        'heartbeat_at': iso(now - timedelta(minutes=2)),
        'jobs': {'reconcile_swap_settlements testnet': {
            'last_run_at': iso(now), 'outcome': 'ok', 'line': '', 'failures_in_a_row': 0, 'last_ok_at': iso(now),
        }},
        'waiting': {},
        'backup': {'ok_at': iso(now - timedelta(hours=3)), 'failed_at': None, 'error': ''},
    }
    status.update(changes)
    return status


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', ALERTS_ENABLED=True, ALERT_EMAILS=[],
    ALERT_STUCK_MINUTES=60, ALERT_REPEAT_HOURS=12, PUBLIC_SITE_URL='https://tome.example.com',
)
class StuckItemTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('player')
        self.now = timezone.now()

    def chain_action(self, txid, minutes_ago, status=ChainAction.STATUS_SENT):
        action = ChainAction.objects.create(user=self.user, kind='send', summary='Send', txid=txid, status=status)
        ChainAction.objects.filter(pk=action.pk).update(created_at=self.now - timedelta(minutes=minutes_ago))
        return action

    def test_only_what_waited_too_long_counts_as_stuck(self):
        self.chain_action('a' * 64, minutes_ago=10)
        self.chain_action('b' * 64, minutes_ago=200, status=ChainAction.STATUS_CONFIRMED)
        # Every check runs against the real tables without an error.
        with self.assertNoLogs('Settings.alerts', 'ERROR'):
            self.assertEqual(alerts.stuck_items(self.now), [])
            # Just started, so the jobs have not had time to report yet.
            with patch.object(alerts, '_started', alerts.time.monotonic()):
                self.assertEqual(alerts.find_problems(self.now), [])

        old = self.chain_action('c' * 64, minutes_ago=90)
        self.chain_action('d' * 64, minutes_ago=70)
        [problem] = alerts.stuck_items(self.now)
        self.assertEqual(problem.key, 'stuck:practice')
        self.assertIn('2 transactions of the Counting House or the games', problem.message)
        # The oldest comes first, so staff know where to start.
        self.assertIn(f'#{old.pk} on {old.network_mode}', problem.message.split(';')[0])

    def test_the_limit_is_a_setting(self):
        self.chain_action('e' * 64, minutes_ago=20)
        with override_settings(ALERT_STUCK_MINUTES=15):
            self.assertEqual([problem.key for problem in alerts.stuck_items(self.now)], ['stuck:practice'])

    def test_a_payout_on_its_way_too_long_is_stuck(self):
        payout = Payout.objects.create(user=self.user, number=1, sats=1000, fee_sats=10, address='tb1qexample')
        Payout.objects.filter(pk=payout.pk).update(created_at=self.now - timedelta(hours=2))
        self.assertEqual([problem.key for problem in alerts.stuck_items(self.now)], ['stuck:payouts'])

    def test_one_broken_check_leaves_the_others(self):
        self.chain_action('f' * 64, minutes_ago=90)
        real = alerts._stuck

        def swaps_table_changed(key, *args):
            if key == 'stuck:swaps':
                raise RuntimeError('table changed')
            return real(key, *args)
        with patch.object(alerts, '_stuck', swaps_table_changed):
            with self.assertLogs('Settings.alerts', 'ERROR'):
                problems = alerts.stuck_items(self.now)
        self.assertEqual([problem.key for problem in problems], ['stuck:practice'])


class LendingPriceTests(TestCase):
    def setUp(self):
        from Frontier.house.models import LendingMarket, Loan, PriceReport, PriceSource
        from Wallet.models import UserWallet, WalletAddress
        from hdwallet.entropies import BIP39Entropy
        self.user = User.objects.create_user('lender')
        wallet = UserWallet.objects.create(user=self.user, name='site', entropy=BIP39Entropy.generate(128), passphrase='')
        numbers = iter(range(1, 100))

        def address():
            number = next(numbers)
            return WalletAddress.objects.create(
                wallet=wallet, network_mode='testnet', address=f'a{number}', wif='', account=0, index=number,
            )

        def action(status=ChainAction.STATUS_CONFIRMED):
            return ChainAction.objects.create(user=self.user, kind='x', summary='x', txid=f'{next(numbers):064x}', status=status)
        market = LendingMarket.objects.create(
            network_mode='testnet', coin='APPLES', receipt_asset='P/LEND_1', vault=address(), opened_by=self.user,
            open_action=action(),
        )
        for locked, status in (('EVR', ChainAction.STATUS_CONFIRMED), ('PEARS', ChainAction.STATUS_CONFIRMED), ('PLUMS', 'sent')):
            Loan.objects.create(
                market=market, borrower=self.user, ticket_asset=f'P#LOAN-{locked}', escrow=address(),
                collateral_coin=locked, collateral_amount=1, principal=1, rate=1, interest_from=timezone.now(),
                open_action=action(status),
            )
        self.source = PriceSource.objects.create(
            network_mode='testnet', name='Desk', reporter=self.user, channel_asset='P~PRC_1', open_action=action(),
        )

        def report(coin):
            PriceReport.objects.create(
                source=self.source, coin=coin, price_evr=2, action=action(), expires_at=timezone.now() + timedelta(hours=1),
            )
        self.report = report

    def test_loans_without_a_current_price_are_named(self):
        [problem] = alerts.lending_prices()
        self.assertEqual(problem.key, 'lending:prices:testnet')
        # The loan still waiting for a block does not count yet.
        self.assertIn('2 open loans use coins on testnet that have fewer than 1 current price report: APPLES, PEARS.', problem.message)
        self.report('APPLES')
        [problem] = alerts.lending_prices()
        self.assertIn('1 open loan uses coins on testnet that have fewer than 1 current price report: PEARS.', problem.message)
        self.report('PEARS')
        self.assertEqual(alerts.lending_prices(), [])
        with self.settings(COUNTING_HOUSE_MIN_PRICE_SOURCES=2):
            [problem] = alerts.lending_prices()
            self.assertIn('fewer than 2 current price reports: APPLES, PEARS', problem.message)


class JobsAndBackupsTests(TestCase):
    def setUp(self):
        self.now = timezone.now()

    def keys(self, status, uptime=timedelta(hours=1)):
        return [problem.key for problem in alerts.jobs_and_backups(self.now, status, uptime)]

    def test_running_jobs_and_a_fresh_backup_are_fine(self):
        self.assertEqual(self.keys(healthy_status(self.now)), [])

    def test_jobs_that_never_reported(self):
        # Just after a start, the jobs have had no time yet.
        self.assertEqual(self.keys({}, uptime=timedelta(minutes=5)), [])
        self.assertEqual(self.keys({}, uptime=timedelta(hours=1)), ['jobs:silent'])

    def test_jobs_that_went_quiet(self):
        status = healthy_status(self.now, heartbeat_at=iso(self.now - timedelta(minutes=45)))
        # Only that: the rest of the note is as old as the silence.
        self.assertEqual(self.keys(status), ['jobs:silent'])

    def test_a_job_failing_again_and_again(self):
        status = healthy_status(self.now)
        job = status['jobs']['reconcile_swap_settlements testnet']
        job.update(outcome='FAILED', failures_in_a_row=2, line='RPC call failed')
        self.assertEqual(self.keys(status), [])
        job['failures_in_a_row'] = 3
        [problem] = alerts.jobs_and_backups(self.now, status, timedelta(hours=1))
        self.assertEqual(problem.key, 'jobs:failing:reconcile_swap_settlements testnet')
        self.assertIn('RPC call failed', problem.message)

    def test_the_node_of_the_site_network_not_ready_for_an_hour(self):
        waiting = {'testnet': {'since': iso(self.now - timedelta(hours=2)), 'reason': 'catching up'},
                   # A site that never uses mainnet has no node for it, so that one waits forever.
                   'mainnet': {'since': iso(self.now - timedelta(days=9)), 'reason': 'no usable answer'}}
        self.assertEqual(self.keys(healthy_status(self.now, waiting=waiting)), ['jobs:node:testnet'])
        waiting['testnet']['since'] = iso(self.now - timedelta(minutes=20))
        self.assertEqual(self.keys(healthy_status(self.now, waiting=waiting)), [])

    def test_a_failed_or_late_backup(self):
        failed = {'ok_at': iso(self.now - timedelta(hours=20)), 'failed_at': iso(self.now), 'error': 'disk full'}
        [problem] = alerts.jobs_and_backups(self.now, healthy_status(self.now, backup=failed), timedelta(hours=1))
        self.assertEqual(problem.key, 'backups:failing')
        self.assertIn('disk full', problem.message)

        late = {'ok_at': iso(self.now - timedelta(hours=30)), 'failed_at': None, 'error': ''}
        self.assertEqual(self.keys(healthy_status(self.now, backup=late)), ['backups:late'])
        # A failure that a good backup followed is over.
        recovered = {'ok_at': iso(self.now), 'failed_at': iso(self.now - timedelta(hours=1)), 'error': 'disk full'}
        self.assertEqual(self.keys(healthy_status(self.now, backup=recovered)), [])

    def test_the_site_reads_what_the_jobs_write(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'jobs-status.json'
            with override_settings(JOBS_STATUS_FILE=str(path)):
                self.assertIsNone(alerts.read_jobs_status())
                path.write_text('{not json')
                self.assertIsNone(alerts.read_jobs_status())
                path.write_text(json.dumps(healthy_status(self.now)))
                self.assertEqual(alerts.read_jobs_status()['backup']['error'], '')

    def test_a_background_worker_that_stopped(self):
        self.assertEqual(alerts.background_worker(self.now), [])
        WorkerState.objects.create(name='main', held_until=self.now + timedelta(seconds=30))
        self.assertEqual(alerts.background_worker(self.now), [])
        WorkerState.objects.filter(name='main').update(held_until=self.now - timedelta(minutes=20))
        self.assertEqual([problem.key for problem in alerts.background_worker(self.now)], ['worker:stopped'])


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', ALERTS_ENABLED=True, ALERT_EMAILS=[],
    ALERT_REPEAT_HOURS=12, PUBLIC_SITE_URL='https://tome.example.com', DEFAULT_FROM_EMAIL='site@example.com',
)
class NotifyTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        User.objects.create_user('boss', email='boss@example.com', is_staff=True)
        User.objects.create_user('root', email='root@example.com', is_superuser=True)
        User.objects.create_user('player', email='player@example.com')
        User.objects.create_user('gone', email='gone@example.com', is_staff=True, is_active=False)
        User.objects.create_user('quiet', is_staff=True)
        self.swaps = alerts.Problem('stuck:swaps', '2 swaps have been settling.')
        self.backup = alerts.Problem('backups:late', 'No backup has been made.')

    def test_staff_with_an_address_get_it_unless_others_are_named(self):
        self.assertEqual(alerts.recipients(), ['boss@example.com', 'root@example.com'])
        with override_settings(ALERT_EMAILS=['ops@example.com']):
            self.assertEqual(alerts.recipients(), ['ops@example.com'])

    def test_a_problem_is_emailed_once_then_again_only_after_the_repeat_time(self):
        alerts.notify([self.swaps, self.backup], self.now)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ['boss@example.com', 'root@example.com'])
        self.assertEqual(message.subject, '[tome.example.com] 2 problems need attention')
        self.assertIn('2 swaps have been settling.', message.body)
        self.assertIn('https://tome.example.com/admin/Settings/alert/', message.body)

        # The checks run every 15 minutes; nothing new means no email.
        for minutes in (15, 30, 45):
            alerts.notify([self.swaps, self.backup], self.now + timedelta(minutes=minutes))
        self.assertEqual(len(mail.outbox), 1)

        new, reminders, cleared = alerts.notify([self.swaps, self.backup], self.now + timedelta(hours=12))
        self.assertEqual((len(new), len(reminders), len(cleared)), (0, 2, 0))
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('Still going on', mail.outbox[1].body)
        self.assertEqual(Alert.objects.get(key='stuck:swaps').emails_sent, 2)

    def test_a_new_problem_beside_an_old_one_sends_only_the_new_one(self):
        alerts.notify([self.swaps], self.now)
        alerts.notify([self.swaps, self.backup], self.now + timedelta(minutes=15))
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[1].subject, '[tome.example.com] 1 problem needs attention')
        self.assertIn('No backup', mail.outbox[1].body)
        self.assertNotIn('swaps', mail.outbox[1].body)

    def test_staff_hear_when_it_is_over_and_again_if_it_comes_back(self):
        alerts.notify([self.swaps], self.now)
        # Gone for one check only: it may come and go, so nothing is said yet.
        alerts.notify([], self.now + timedelta(minutes=15))
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(Alert.objects.get(key='stuck:swaps').active)

        alerts.notify([], self.now + timedelta(minutes=45))
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[1].subject, '[tome.example.com] All clear')
        self.assertIn('Over now', mail.outbox[1].body)
        self.assertFalse(Alert.objects.get(key='stuck:swaps').active)

        alerts.notify([self.swaps], self.now + timedelta(hours=1))
        self.assertEqual(len(mail.outbox), 3)
        self.assertIn('New:', mail.outbox[2].body)

    def test_two_programs_checking_at_once_send_it_once(self):
        alerts.notify([self.swaps], self.now)
        alerts.notify([self.swaps], self.now + timedelta(seconds=5))
        self.assertEqual(len(mail.outbox), 1)
        alert = Alert.objects.get(key='stuck:swaps')
        # The other program read the row before this one claimed it: its claim finds nothing to change.
        self.assertEqual(Alert.objects.filter(pk=alert.pk, last_emailed_at=None).update(last_emailed_at=self.now), 0)

    def test_a_failed_email_is_tried_again_at_the_next_check(self):
        with patch.object(alerts, 'send_mail', side_effect=OSError('mail server down')):
            with self.assertLogs('Settings.alerts', 'ERROR'):
                self.assertEqual(alerts.notify([self.swaps], self.now), ([], [], []))
        self.assertIsNone(Alert.objects.get(key='stuck:swaps').last_emailed_at)
        alerts.notify([self.swaps], self.now + timedelta(minutes=15))
        self.assertEqual(len(mail.outbox), 1)

    def test_without_anyone_to_tell_it_waits_for_someone(self):
        User.objects.filter(is_staff=True).update(email='')
        User.objects.filter(is_superuser=True).update(email='')
        with self.assertLogs('Settings.alerts', 'WARNING'):
            alerts.notify([self.swaps], self.now)
        self.assertEqual(len(mail.outbox), 0)
        User.objects.filter(username='boss').update(email='boss@example.com')
        alerts.notify([self.swaps], self.now + timedelta(minutes=15))
        self.assertEqual(len(mail.outbox), 1)

    def test_switched_off(self):
        with override_settings(ALERTS_ENABLED=False), patch.object(alerts, 'find_problems', return_value=[self.swaps]):
            alerts.check(self.now)
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(Alert.objects.exists())

    def test_the_command_lists_and_sends(self):
        output = StringIO()
        with patch.object(alerts, 'find_problems', return_value=[self.swaps]):
            call_command('check_alerts', '--dry-run', stdout=output)
            self.assertEqual(len(mail.outbox), 0)
            self.assertIn('2 swaps have been settling.', output.getvalue())
            call_command('check_alerts', stdout=output)
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(output.getvalue().strip().endswith('emailed 1 new, 0 reminder(s), 0 over.'))


class CheckSoonTests(SimpleTestCase):
    def test_checks_start_after_a_few_minutes_and_come_every_fifteen(self):
        with patch.object(alerts, 'check') as check, patch.object(alerts, '_last_check', None), \
                patch.object(alerts, '_started', 1000.0), patch.object(alerts.time, 'monotonic') as clock:
            for seconds, expected in ((1060, 0), (1301, 1), (1400, 1), (2201, 2), (2300, 2)):
                clock.return_value = seconds
                alerts.check_soon()
                self.assertEqual(check.call_count, expected, seconds)


class JobsStatusFileTests(TestCase):
    """deploy/jobs.py writes down what it did, for the alerts above."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        path = settings.PROJECT_ROOT / 'deploy' / 'jobs.py'
        spec = importlib.util.spec_from_file_location('deploy_jobs_for_alerts', path)
        self.jobs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.jobs)
        self.source = self.folder / 'db.sqlite3'
        with sqlite3.connect(self.source) as connection:
            connection.execute('CREATE TABLE wallets (name TEXT)')
        self.jobs.DATABASES, self.jobs.BACKUPS = [self.source], self.folder / 'backups'
        self.jobs.status.clear()

    def read(self):
        return json.loads((self.folder / 'jobs-status.json').read_text())

    def test_a_backup_and_each_job_are_written_down(self):
        with patch('builtins.print'):
            self.jobs.back_up_if_due()
        self.assertTrue(self.read()['backup']['ok_at'])
        self.assertIsNone(self.read()['backup']['failed_at'])

        outcomes = iter([(False, 'RPC call failed'), (False, 'RPC call failed'), (True, 'done')])
        with patch('builtins.print'), patch.object(self.jobs, 'manage', lambda *command: next(outcomes)):
            for _round in range(2):
                self.jobs.run_due([(['refresh_lucky'], 0)], {})
            self.assertEqual(self.read()['jobs']['refresh_lucky']['failures_in_a_row'], 2)
            self.assertIsNone(self.read()['jobs']['refresh_lucky']['last_ok_at'])
            self.jobs.run_due([(['refresh_lucky'], 0)], {})
        job = self.read()['jobs']['refresh_lucky']
        self.assertEqual((job['outcome'], job['failures_in_a_row']), ('ok', 0))
        self.assertTrue(job['last_ok_at'])
        self.assertTrue(self.read()['heartbeat_at'])

    def test_a_failed_backup_is_written_down(self):
        self.source.unlink()
        with patch('builtins.print'):
            self.jobs.back_up_if_due()
        backup = self.read()['backup']
        self.assertTrue(backup['failed_at'])
        self.assertIn('was not found', backup['error'])

    def test_what_the_jobs_write_passes_the_site_checks(self):
        with patch('builtins.print'):
            self.jobs.save_status(started_at=self.jobs.now_text(), jobs={}, waiting={})
            self.jobs.back_up_if_due()
        with override_settings(JOBS_STATUS_FILE=str(self.folder / 'jobs-status.json')):
            self.assertEqual(alerts.jobs_and_backups(timezone.now(), None, timedelta(hours=1)), [])
