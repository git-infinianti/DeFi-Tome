from io import StringIO
from unittest.mock import patch

import httpx
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import TestCase

from Media.kubo_api import KuboAPIUploader
from Media.models import IPFSUpload
from Wallet.models import AssetCreationRequest


class FakeNode:
    """Answers the calls of a Kubo node that KuboAPIUploader makes."""

    def __init__(self):
        self.pins, self.files, self.listing_works = set(), {}, True

    def __call__(self, request):
        command = request.url.path.removeprefix('/api/v0/')
        args = request.url.params.get_list('arg')
        if command == 'version':
            return httpx.Response(200, json={'Version': '0.42.0'})
        if command == 'add':
            cid = 'Qm' + str(len(request.content))
            if request.url.params.get('only-hash') != 'true' and request.url.params['pin'] == 'true':
                self.pins.add(cid)
            return httpx.Response(200, json={'Hash': cid, 'Name': 'x', 'Size': '1'})
        if command == 'pin/ls' and args[0] in self.pins:
            return httpx.Response(200, json={'Keys': {args[0]: {'Type': 'recursive'}}})
        if command == 'files/stat' and args[0] in self.files:
            return httpx.Response(200, json={'Hash': self.files[args[0]]})
        if command == 'files/cp' and self.listing_works:
            self.files[args[1]] = args[0].removeprefix('/ipfs/')
            return httpx.Response(200)
        return httpx.Response(500, json={'Message': 'refused'})


class IPFSFilesTests(TestCase):
    def setUp(self):
        self.node = FakeNode()
        client = httpx.Client
        transport = httpx.MockTransport(self.node)
        for target, replacement in (
            ('Media.kubo_api.httpx.Client', lambda **options: client(transport=transport, **options)),
            ('Media.kubo_api.httpx.post', lambda url, **options: client(transport=transport).post(url, **options)),
        ):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def upload(self, content=b'one', **options):
        return KuboAPIUploader().upload_bytes(content, file_name='A/B #1.png', show_in_files=True, **options).cid

    def test_uploads_are_pinned_and_listed(self):
        cid = self.upload()
        self.assertEqual(self.upload(), cid)
        self.assertTrue(KuboAPIUploader().is_pinned(cid))
        self.assertEqual(self.node.files, {'/DeFi Tome/B _1.png': cid})

        other = self.upload(b'another')
        self.assertEqual(self.node.files[f'/DeFi Tome/B _1 {other}.png'], other)

    def test_a_dry_run_leaves_nothing_behind(self):
        self.upload(only_hash=True)
        self.assertEqual((self.node.pins, self.node.files), (set(), {}))

    def test_an_upload_counts_even_if_it_cannot_be_listed(self):
        self.node.listing_works = False
        self.assertIn(self.upload(), self.node.pins)

    def test_command_lists_older_files_and_reports_missing_ones(self):
        user = User.objects.create_user('maker')
        IPFSUpload.objects.create(user=user, original_filename='logo.png', ipfs_hash='QmLogo')
        for name, status, cid in (('ROOT/SUB', 'broadcast', 'QmDetails'), ('CHECKED', 'accepted', 'QmChecked')):
            AssetCreationRequest.objects.create(
                creator=user, asset_kind='main', asset_name=name, source_address='a',
                parameters={'ipfs_hash': cid}, status=status,
            )
        self.node.pins = {'QmDetails'}
        output = StringIO()
        call_command('ipfs_files', stdout=output)
        self.assertEqual(self.node.files, {'/DeFi Tome/ROOT_SUB details.json': 'QmDetails'})
        self.assertIn('QmLogo logo.png: not pinned', output.getvalue())
        self.assertIn('1 of 2 files are pinned', output.getvalue())

        with patch('Media.management.commands.ipfs_files.storage_is_ready', return_value=False):
            with self.assertRaisesMessage(CommandError, 'Open IPFS Desktop'):
                call_command('ipfs_files')
