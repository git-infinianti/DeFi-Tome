import json
from collections import Counter

import requests
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from API.models import MessageChannelPolicy
from Settings.mail import sends_email
from Settings.networks import CHAIN_NAMES, site_network
from Tome.rpc_client import RPC, using_network_mode


def node_report(expected_network=None):
    """Return whether the node has caught up with its peers, and a sentence saying where it is."""
    try:
        chain = RPC.getblockchaininfo()
        peers = int(RPC.getnetworkinfo()['connections'])
        blocks, headers = int(chain['blocks']), int(chain['headers'])
    except Exception as exc:
        return False, f'no usable answer ({type(exc).__name__}); it may still be starting'
    if expected_network is not None and chain.get('chain') != CHAIN_NAMES[expected_network]:
        return False, f'the RPC node is on the wrong chain for {expected_network}; check RPC settings'
    if not peers:
        return False, f'at block {blocks:,}, but connected to no other node'
    if chain.get('initialblockdownload') is True or blocks == 0 or headers - blocks > 1:
        return False, f'catching up, at block {blocks:,} of {headers:,} ({peers} peers)'
    return True, f'up to date at block {blocks:,} ({peers} peers)'


def ipfs_report():
    try:
        response = requests.post(f'{settings.IPFS_STORAGE_API_URL.rstrip("/")}/version', timeout=5)
        response.raise_for_status()
        return True, f'running, version {response.json()["Version"]}'
    except Exception as exc:
        return False, f'no usable answer ({type(exc).__name__})'


def sharing_report(network):
    """Whether this site and other copies of DeFi Tome can see each other's swaps, markets and games."""
    from Casino import shared_games
    from DeFi import shared_swaps
    from Lightning import relays
    from Lightning.models import WorkerState
    from Listings import shared_markets
    from Lucky import elsewhere
    from Chain import elsewhere as pools_elsewhere

    if not relays.is_configured():
        return False, 'off, because of EVRLIGHT_RELAYS in .env'
    if not WorkerState.objects.filter(name='main', held_until__gt=timezone.now()).exists():
        return False, 'the background worker is not running; start the site the usual way, or run_lightning'
    names = {
        shared_swaps.TOPIC: 'swap', shared_markets.TOPIC: 'market', elsewhere.TOPIC: 'casino', shared_games.TOPIC: 'game list',
        shared_games.TOWN_TOPIC: 'town list', shared_games.COMPANY_TOPIC: 'company list', pools_elsewhere.TOPIC: 'pools and lending note',
    }
    now = timezone.now()
    since = int((now - shared_swaps.OFFER_LIFETIME).timestamp())
    found = relays.exchange([], [
        {'kinds': [shared_swaps.KIND_SWAP], '#t': [topic], 'limit': 200, 'since': since} for topic in names
    ])
    if not found.answered:
        return False, f'no answer from {", ".join(settings.EVRLIGHT_RELAYS)}'
    silent = [url for url in settings.EVRLIGHT_RELAYS if url not in found.answered]
    counts, others, elsewhere_too = {True: Counter(), False: Counter()}, set(), 0
    for event in found.events:
        try:
            note = json.loads(event['content'])
        except (ValueError, RecursionError):
            continue
        if not isinstance(note, dict) or note.get('ended') or note.get('games') == []:
            continue
        topic = next((tag[1] for tag in event['tags'] if len(tag) > 1 and tag[0] == 't' and tag[1] in names), None)
        is_own = event['pubkey'] == shared_swaps._site()
        if topic is None:
            continue
        if note.get('network') != network:
            elsewhere_too += not is_own
            continue
        counts[is_own][names[topic]] += 1
        if not is_own:
            others.add(event['pubkey'])

    def in_words(counter):
        return ', '.join(f'{count} {name}{"" if count == 1 else "s"}' for name, count in counter.items()) or 'nothing'
    text = f'sent from here: {in_words(counts[True])}; from {len(others)} other cop{"y" if len(others) == 1 else "ies"} on {network.title()}: {in_words(counts[False])}'
    if elsewhere_too:
        text += f'; {elsewhere_too} more on the other network, which are not shown while this site is on {network.title()}'
    if silent:
        text += f'; no answer from {", ".join(silent)}'
    return True, text


class Command(BaseCommand):
    help = 'Show whether the node, IPFS and the optional parts of this site are ready.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--synced',
            action='store_true',
            help='Only check that the node has caught up; fail if it has not.',
        )

        parser.add_argument('--network', choices=['mainnet', 'testnet'], help='Whose node to check: the network of the site.')
        parser.add_argument('--check-network', action='store_true', help='Also require the RPC node to identify its expected chain.')

    def handle(self, *args, **options):
        network = options['network'] or site_network()
        with using_network_mode(network):
            synced, node = node_report(network if options['check_network'] else None)
        if options['synced']:
            if not synced:
                raise CommandError(node)
            self.stdout.write(node)
            return

        ipfs_ok, ipfs = ipfs_report()
        sharing_ok, sharing = sharing_report(network)
        channel = MessageChannelPolicy.objects.filter(
            status='active',
            network_mode=network,
            chain_metadata_status=MessageChannelPolicy.CHAIN_METADATA_STATUS_VERIFIED,
        ).exists()
        google = settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET
        discord = settings.DISCORD_OAUTH_CLIENT_ID and settings.DISCORD_OAUTH_CLIENT_SECRET
        rows = [
            ('Network', True, f'the site is on {site_network().title()}'),
            (f'{network.title()} node', synced, node),
            ('IPFS', ipfs_ok, ipfs),
            ('Other copies', sharing_ok, sharing),
            ('Sending', not settings.CHAIN_BROADCAST_PAUSED, 'paused' if settings.CHAIN_BROADCAST_PAUSED else 'on'),
            ('Admin account', User.objects.filter(is_superuser=True).exists(), ''),
            ('Swap channel', channel, 'active' if channel else 'not set up; swaps are refused until it is'),
            ('Emails', sends_email(), f'sent from {settings.DEFAULT_FROM_EMAIL}' if sends_email() else 'not set up; they are only printed in the logs'),
            ('Google sign-in', bool(google), 'keys set' if google else 'no keys'),
            ('Discord sign-in', bool(discord), 'keys set' if discord else 'no keys'),
        ]
        for name, ready, detail in rows:
            self.stdout.write(f'{"[ok]" if ready else "[--]"} {name}{": " + detail if detail else ""}')
