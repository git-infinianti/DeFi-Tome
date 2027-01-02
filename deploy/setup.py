"""Create deploy/.env with fresh secrets. Never changes a file that already exists."""
import base64
import os
import secrets
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = """\
# Settings and secrets of this DeFi Tome test site. Never share this file.
# Keep a copy somewhere safe: without WALLET_ENCRYPTION_KEYS, wallets cannot be recovered.
# After a change, start the site again.

# Optional parts, separated by commas: domain (your own domain, through Cloudflare),
# public (a free address, through Tailscale),
# lightning (sales paid with test bitcoin; also set LIGHTNING_NETWORK)
COMPOSE_PROFILES=

# Public address, without https://, for example defitome.com
PUBLIC_HOST=
# Connects your own domain. From your tunnel's page in the Cloudflare dashboard
CLOUDFLARE_TUNNEL_TOKEN=
# Only for signing Tailscale in without opening the link in its log
TAILSCALE_AUTH_KEY=

# Discord bot. It runs when its token is set, and is updated from GitHub at every start.
DISCORD_BOT_TOKEN=
COMPANION_BOT_INVITE_URL=
# Channel id for the weekly arcade leaderboard. Empty turns it off.
LEADERBOARD_CHANNEL_ID=

# An email address or link for questions, shown to everyone on the terms and privacy pages.
SITE_CONTACT=

# Verification emails: a Gmail or Google Workspace address and its app password, without spaces.
# Steps: .github/docs/TEST_SITE.md
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=

# Sign-in with Google and Discord. Steps: .github/docs/SOCIAL_SIGN_IN.md
GOOGLE_OAUTH_CLIENT_ID=
GOOGLE_OAUTH_CLIENT_SECRET=
DISCORD_OAUTH_CLIENT_ID=
DISCORD_OAUTH_CLIENT_SECRET=

# Lightning sales. Steps: .github/docs/LIGHTNING.md
# Bitcoin test network: signet or testnet4. Empty turns Lightning off.
LIGHTNING_NETWORK=
# Relays that show chosen offers in other EvrLight apps. Shared offers are public.
EVRLIGHT_RELAYS=

# Optional extra Evrmore nodes to sync with, separated by commas: an address, or address:port.
# The nodes start from a built-in list; this helps when those no longer answer.
MAINNET_PEERS=
TESTNET_PEERS=

# Optional faster chain reconciliation (private Compose ZeroMQ notifications).
# Scheduled RPC checks continue even if notifications are missed.
CHAIN_ZMQ_ENABLED=False

# Optional public EVR/USD quote API keys; keyless requests are tried otherwise.
CMC_PRO_API_KEY=
COINGECKO_DEMO_API_KEY=

# Additional whole units of the local confirmed root paid on service creation. 0 disables.
ROOT_SERVICE_FEE_MAINNET=1
ROOT_SERVICE_FEE_TESTNET=1

# Conservative new town-currency credit limits; high values cannot bypass the guard.
TOWN_CREDIT_REPORT_SOURCES=3
TOWN_CREDIT_PRICE_HOURS=6
TOWN_CREDIT_LTV_PERCENT=30
TOWN_CREDIT_POOL_PERCENT=10
TOWN_CREDIT_UTILIZATION_PERCENT=80
TOWN_CREDIT_DIVERGENCE_PERCENT=25

# Emergency stop: True keeps every transaction from being sent
CHAIN_BROADCAST_PAUSED=False
# The same for real coins only: False keeps them from being sent, also when the site is on Mainnet
MAINNET_BROADCAST_ENABLED=True

# Created for this site. Do not change these.
DJANGO_SECRET_KEY={django}
EVRMORE_AUTH_JWT_SECRET={jwt}
WALLET_ENCRYPTION_KEYS={wallet}
RPC_PASSWORD={rpc}
COMPANION_BOT_KEY={companion}
"""


def main():
    backups = HERE / 'backups'
    backups.mkdir(exist_ok=True)
    if hasattr(os, 'chown') and os.geteuid() == 0:
        os.chown(backups, 1000, 1000)  # the account the containers use
    content = TEMPLATE.format(
        django=secrets.token_urlsafe(50),
        jwt=secrets.token_urlsafe(50),
        wallet=base64.urlsafe_b64encode(os.urandom(32)).decode(),
        rpc=secrets.token_urlsafe(32),
        companion=secrets.token_urlsafe(32),
    )
    path = HERE / '.env'
    try:
        # "x" refuses to replace an existing file, whose keys protect real wallets.
        with open(path, 'x', encoding='utf-8', opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
            file.write(content)
    except FileExistsError:
        print(f'{path.name} already exists and was left alone.')
        return
    owner = HERE.stat()
    if hasattr(os, 'chown') and os.geteuid() == 0:
        os.chown(path, owner.st_uid, owner.st_gid)
    print('Created deploy/.env with new secrets.')


if __name__ == '__main__':
    main()
