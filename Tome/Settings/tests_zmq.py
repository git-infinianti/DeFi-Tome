"""Private chain notification hints: no real node, wallets or transactions."""
import importlib.util
import time
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from Settings.management.commands import site_status


def jobs_module():
    spec = importlib.util.spec_from_file_location('jobs_zmq', settings.PROJECT_ROOT / 'deploy/jobs.py')
    jobs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(jobs)
    jobs.status.update(jobs={}, waiting={}, chain_events={})
    return jobs


def frame(topic, sequence, payload=b'x' * 32):
    return [topic, payload, sequence.to_bytes(4, 'little')]


class ChainHintTests(SimpleTestCase):
    def setUp(self):
        self.jobs = jobs_module()
        self.hints = self.jobs.ChainHints({'testnet': 'inproc://test', 'mainnet': 'inproc://main'})

    def test_opt_in_and_network_isolation(self):
        endpoints = self.jobs.notification_endpoints
        self.assertEqual(endpoints(False, 'tcp://test:28332', 'tcp://main:28332'), {})
        self.assertEqual(endpoints(True, 'tcp://test:28332', ''), {'testnet': 'tcp://test:28332'})
        with patch.object(self.jobs, 'log'):
            self.assertEqual(endpoints(True, 'tcp://same:28332', 'tcp://same:28332'), {})
            self.assertEqual(endpoints(True, 'garbage', ''), {})

    def test_sequence_validation_gap_wrap_storm_and_reconnect(self):
        j, h = self.jobs, self.hints
        for invalid in ([], [b'hashtx'], [b'x', b'x'*32, b'x'*4],
                        [b'hashtx', b'x'*31, b'x'*4], [b'hashtx', b'x'*32, b'x'*3], None):
            self.assertFalse(h.receive('testnet', invalid))
        self.assertFalse(h.receive('unknown', frame(b'hashtx', 1)))
        self.assertEqual(h.take_due(0), {})
        h.receive('testnet', frame(b'hashtx', 0xffffffff))
        self.assertEqual(h.take_due(0), {'testnet': j.TX_HINT | j.CATCHUP_HINT})
        h.receive('testnet', frame(b'hashtx', 0xffffffff))
        self.assertEqual(h.take_due(30), {})
        for seq in range(1000):
            h.receive('testnet', frame(b'hashtx', seq))
        self.assertEqual(h.take_due(29), {})
        self.assertEqual(h.take_due(30), {'testnet': j.TX_HINT})
        h.receive('testnet', frame(b'hashtx', 1005))
        h.receive('mainnet', frame(b'hashblock', 5))
        self.assertEqual(h.take_due(31), {'mainnet': j.BLOCK_HINT | j.CATCHUP_HINT})
        self.assertEqual(h.take_due(60), {'testnet': j.TX_HINT | j.CATCHUP_HINT})
        h.reconnect('testnet')
        self.assertEqual(h.take_due(90), {'testnet': j.CATCHUP_HINT})
        h.receive('testnet', frame(b'hashtx', 1))
        self.assertEqual(h.take_due(120), {'testnet': j.TX_HINT | j.CATCHUP_HINT})

    def test_only_chain_checks_wake_early_periodic_fallback(self):
        j, h = self.jobs, self.hints
        next_run, last_run, waiting = {}, {}, set()
        with patch.object(j, 'manage', return_value=(True, 'ok')) as manage, \
                patch.object(j, 'save_status'), patch.object(j, 'log'), patch.object(j.time, 'monotonic', return_value=500):
            j.reconcile_round(next_run, last_run, waiting, h, {'testnet': j.TX_HINT}, periodic=False)
            self.assertEqual([c.args for c in manage.call_args_list], [
                ('site_status', '--synced', '--network', 'testnet', '--check-network'),
                ('refresh_chain', '--network', 'testnet')])
            self.assertEqual(j.status['chain_events'], {})
            manage.reset_mock()
            j.reconcile_round(next_run, last_run, waiting, h, {'mainnet': j.BLOCK_HINT}, periodic=False)
            self.assertEqual({c.args[0] for c in manage.call_args_list}, {'site_status', *j.BLOCK_COMMANDS})
            self.assertTrue(all('mainnet' in c.args for c in manage.call_args_list))
            self.assertEqual(set(j.status['chain_events']), {'mainnet'})
            manage.reset_mock()
            j.reconcile_round(next_run, last_run, waiting, h, {'mainnet': j.BLOCK_HINT}, periodic=False)
            self.assertEqual([c.args[0] for c in manage.call_args_list], ['site_status'])
            manage.reset_mock()
            j.reconcile_round(next_run, last_run, waiting, h, {}, periodic=True)
            self.assertIn('run_poker_tables', {c.args[0] for c in manage.call_args_list})
            self.assertIn('refresh_quibloom', {c.args[0] for c in manage.call_args_list})
            self.assertIn('check_alerts', {c.args[0] for c in manage.call_args_list})

    def test_unready_fails_closed_and_retries(self):
        j, h = self.jobs, self.hints
        with patch.object(j, 'manage', return_value=(False, 'wrong chain')) as manage, \
                patch.object(j, 'save_status'), patch.object(j, 'log'), patch.object(j.time, 'monotonic', return_value=500):
            j.reconcile_round({}, {}, set(), h, {'testnet': j.BLOCK_HINT}, periodic=False)
            manage.assert_called_once_with('site_status', '--synced', '--network', 'testnet', '--check-network')
            self.assertEqual(j.status['chain_events'], {})
            self.assertEqual(h.take_due(619), {})
            self.assertEqual(h.take_due(620), {'testnet': j.CATCHUP_HINT})

    def test_real_zmq_publisher_wakes_scheduler(self):
        import zmq
        ctx = zmq.Context()
        pub = ctx.socket(zmq.PUB)
        pub.bind('inproc://test-publisher')
        hints = self.jobs.ChainHints({'testnet': 'inproc://test-publisher'}, context=ctx, interval=.05)
        try:
            hints.start()
            deadline = time.monotonic() + 3
            received = {}
            i = 0
            while not received and time.monotonic() < deadline:
                pub.send_multipart(frame(b'hashblock', i))
                received = hints.wait_until(min(time.monotonic() + .05, deadline))
                i += 1
            self.assertEqual(received, {'testnet': self.jobs.BLOCK_HINT | self.jobs.CATCHUP_HINT})
        finally:
            hints.close()
            pub.close(linger=0)
            ctx.term()

    def test_rpc_network_and_initial_sync_checked(self):
        with patch.object(site_status, 'RPC') as rpc:
            rpc.getnetworkinfo.return_value = {'connections': 2}
            rpc.getblockchaininfo.return_value = {'chain': 'test', 'blocks': 50, 'headers': 50}
            self.assertFalse(site_status.node_report('mainnet')[0])
            self.assertTrue(site_status.node_report('testnet')[0])
            rpc.getblockchaininfo.return_value['initialblockdownload'] = True
            self.assertFalse(site_status.node_report('testnet')[0])


class WalletEventTests(SimpleTestCase):
    def setUp(self):
        from django.test import RequestFactory
        from types import SimpleNamespace
        self.factory = RequestFactory()
        self.user = SimpleNamespace(is_authenticated=True, user_wallet=object())
        self.config = self.settings(CHAIN_ZMQ_ENABLED=True,
                                    CHAIN_ZMQ_TESTNET_URL='tcp://test:28332',
                                    CHAIN_ZMQ_MAINNET_URL='tcp://main:28332')
        self.config.enable()
        self.addCleanup(self.config.disable)

    def test_marker_authenticated_network_specific_and_no_rpc(self):
        from Wallet import views
        import json
        request = self.factory.get('/portfolio/balance-events/')
        request.user = self.user
        with patch.object(views, '_active_network_mode', return_value='testnet'), \
                patch.object(views.WalletPreferences.objects, 'filter') as prefs, \
                patch('Settings.alerts.read_jobs_status', return_value={
                    'chain_events': {'testnet': {'revision': '123', 'private': 'ignored'},
                                     'mainnet': {'revision': '456'}},
                    'jobs': {'private': 'ignored'}}), \
                patch.object(views, '_sync_user_evr_balance') as sync:
            prefs.return_value.exists.return_value = True
            response = views.balance_events(request)
            self.assertEqual(json.loads(response.content), {'enabled': True, 'network': 'testnet', 'revision': '123'})
            self.assertIn('no-store', response['Cache-Control'])
            sync.assert_not_called()
            prefs.return_value.exists.return_value = False
            self.assertEqual(json.loads(views.balance_events(request).content),
                             {'enabled': False, 'network': 'testnet', 'revision': None})
            request = self.factory.post('/portfolio/balance-events/')
            request.user = self.user
            self.assertEqual(views.balance_events(request).status_code, 405)

    def test_stale_network_balance_request_rejected_before_rpc(self):
        from Wallet import views
        request = self.factory.post('/portfolio/sync-balance/', {'page_network': 'mainnet'},
                                    HTTP_ACCEPT='application/json')
        request.user = self.user
        with patch.object(views, '_active_network_mode', return_value='testnet'), \
                patch.object(views, '_sync_user_evr_balance') as sync:
            self.assertEqual(views.sync_balance(request).status_code, 409)
            sync.assert_not_called()
