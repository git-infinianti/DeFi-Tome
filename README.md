# DeFi Tome

DeFi Tome is a testnet-stage Django application for wallet operations, native
asset management, peer-to-peer trading, and chain exploration on EVRMore. The
project is focused on native EVR and EVRMore assets: no wrapped assets, bridges,
or off-chain custody are required for its settlement workflows. The server does
hold each user's wallet keys and signs for them, so whoever runs it is trusted
with those wallets.

> **Project status:** Active testnet alpha. The wallet, asset, market, and
> atomic-swap workflows are implemented and covered by automated tests, but the
> application has not completed an independent security audit and is not ready
> for production custody or mainnet settlement.

## Product Direction

DeFi Tome is evolving into an operational console for EVRMore rather than a
collection of disconnected protocol demos. The near-term priorities are:

1. Harden native raw-transaction workflows on testnet.
2. Make settlement, recovery, and chain reconciliation observable and safe.
3. Complete a security review and controlled testnet release.
4. Promote proven workflows to mainnet incrementally.
5. Expand lending, oracle, and liquidity features only after the trading and
   custody foundations are mature.

## Implemented Features

### Wallet and Authentication

- Django registration, login, email verification, and session management.
- EVRMore address authentication using signed, one-time challenges.
- HD wallet creation, derived address profiles, backup, QR receive, and
  transaction history views.
- Mainnet/testnet selection, each served by your own node.
- Stored balance snapshots so normal page rendering does not depend on a live
  node response.
- Optional SafeTrade credential storage and member-profile synchronization.

### Native EVRMore Transactions and Assets

- Manual raw transaction construction and signing for EVR transfers, asset
  transfers, issuance operations, and atomic settlement.
- `testmempoolaccept` preflight before transaction broadcast.
- EVR, asset, and authorization-token change returned to the source address.
- Mempool-aware UTXO selection and relay-fee-floor enforcement.
- Tracked main, sub, unique, messaging, qualifier, and restricted asset roles.
- Admin asset-creation workspace with dry-run/preflight support.
- IPFS-backed asset metadata and unique-asset mint requests.

### Atomic Swaps and Markets

- P2P atomic-swap offers containing exactly one native unique asset.
- Settlement in EVR or a tracked fungible main/sub-asset.
- Single raw atomic settlement transactions for asset-to-EVR and
  asset-to-asset swaps.
- Funding locks, expiry cleanup, cancellation, reconciliation state, and
  network isolation.
- Fungible market registry and order book with limit, market, and stop-loss
  order workflows.
- Canonical routes at `/defi/p2p/dex/<base>-<quote>/` and `/defi/p2p/available/`, with redirects
  retained for older listing URLs.

### Messaging Channels and Metadata Governance

- Canonical `ROOT~CHANNEL` assets for governed console workflows.
- Raw messaging-channel issuance and raw transfer-with-message lifecycle events.
- Schema-versioned IPFS metadata bound to the asset's on-chain CID.
- Chain metadata verification, policy revisions, deprecation, subscription,
  and scan/export administration.
- Atomic swaps fail closed when no active, verified channel covers the full
  lifecycle or when a required event cannot be published.

### Discord Companion

- One-time codes that link an account to [Evrmore Bot](https://github.com/git-infinianti/Evrmore-Bot).
- A read-only API that gives the bot balances, open offers, and markets.
- No access to keys: the bot cannot spend from a DeFi Tome wallet or accept trades.
- See the [companion setup guide](.github/docs/DISCORD_COMPANION.md).

### Selling for Bitcoin over Lightning

- Assets sold for test bitcoin with [EvrLight](https://github.com/EvrmoreOrg/EvrLight): either
  both sides are exchanged, or both go back.
- Sales on this site, and optionally in other EvrLight apps through a public relay.
- Everyone can sell. The site's Lightning node receives the bitcoin and pays it out to the seller's wallet. Sellers can connect their own node instead.
- Test bitcoin on Testnet, real bitcoin on Mainnet. See [how it works](.github/docs/LIGHTNING.md).

### Clubs, Members-Only Coins, News and Creator Earnings

- Clubs whose badges can't be sold or copied, joined in one transaction, also from other copies of DeFi Tome.
- Coins that only people with certain badges can hold. Their creators can freeze, pause and change the rule.
- News channels that creators can hand to someone who posts for them.
- Creators can earn EVR each time their coin or item is sent (needs Evrmore 2.0). See [how it works](.github/docs/CLUBS_AND_BADGES.md).

### Explorer, Media, API, and Interface

- Explorer that says in plain words what each transaction did, with pages for blocks, addresses, waiting payments and the network.
- Asset explorer: search, filter and sort all assets, and see who holds, made and runs each one.
- The same data as JSON under `/explorer/api/`. Everything comes from the site's own nodes, never from sample data.
- Kubo/IPFS upload, preview, edit, and deletion workflows.
- RIP-0010 address metadata tags and verification.
- API key management and a restricted RPC procedure catalog.
- A stable version 1 of the API, described at `/api/v1/openapi.json`, with a Python client in `sdk/python`.
- API surfaces for chain reads, assets, contracts, and message-channel
  administration.
- Public welcome page at `/` and a plain-English guide at `/learn/` for people
  who are new to cryptocurrency.
- Responsive dashboard. Every page extends `User/templates/site/base.html` and
  takes its colors, type, and controls from `static/css/app-theme.css`, in dark
  and light themes.

## Experimental Surfaces

The Counting House of Quib Frontier has token pools, lending, savings and price reports. All of it runs
on the Evrmore network the site is on, with ordinary Evrmore assets and transactions; see
[how it works](.github/docs/COUNTING_HOUSE.md). It is not
audited, and the site holds the keys of the shared pots. Contract records are still
research.

[Quibloom](.github/docs/QUIBLOOM.md) is a pet game in the arcade. Admins can open their own games with a coin and rules of
their choice, and every payout carries a proof of game that anyone can replay.

[Quib Frontier](.github/docs/FRONTIER.md) is a trading town for grown quibs: gathering, a market, savings, loans, expeditions and guilds.
Prices move, and loans and expeditions can go wrong.

[Quib Exchange](.github/docs/EXCHANGE.md) is a stock market game on top of the ordinary market: quib companies around coins that already have a use,
paid from a small fee on trades. Prices can fall.

[The casino](.github/docs/CASINO.md) is the night district of a town in Quib Frontier: slot machines, mini games and card games, with the
coin of the town as chips. Bets can be lost.

## Architecture

```text
DeFiTome/
├── Tome/
│   ├── Tome/       # Project settings, canonical URLs, routed RPC client
│   ├── User/       # Accounts, email verification, wallet authentication
│   ├── Wallet/     # HD wallets, UTXOs, raw transactions, asset operations
│   ├── Listings/   # Market registry, order book, listings, NFT records
│   ├── DeFi/       # Atomic swaps and experimental protocol modules
│   ├── Explorer/   # Chain explorer views and normalized chain data
│   ├── Media/      # IPFS files and RIP-0010 address metadata
│   ├── Lightning/  # Sales for bitcoin over Lightning (EvrLight)
│   ├── Companion/  # Discord account linking and the Evrmore Bot API
│   ├── API/        # API keys, RPC catalog, messaging channel policies
│   ├── Settings/   # User, network, RPC, and appearance preferences
│   └── static/     # Shared operational interface theme
├── scripts/        # Local-node diagnostics and raw transaction probes
└── .github/
    ├── docs/       # Maintainer and protocol implementation references
    └── skills/     # EVRMore engineering workflow and validation guidance
```

### Technology

- Python and Django 6.0
- SQLite for local development through the Django ORM
- `evrmore-rpc` with routed public and local-node backends
- `coincurve`, `ecdsa`, `hdwallet`, and related cryptographic libraries
- Kubo/IPFS for metadata and media
- Server-rendered Django templates with vanilla JavaScript and shared CSS

## Run a Test Site

With Docker installed, start the site, a testnet node, IPFS and backups together:
double-click `test-site.cmd` on Windows or `test-site.command` on Mac, or run
`./test-site.sh` on Linux. The [guide](.github/docs/TEST_SITE.md) covers a public address,
the Discord bot, and what it costs to run.

## Local Development

### Prerequisites

- Python 3.12 or newer
- A Python virtual environment
- Your own Evrmore node for each network you use. The app reads, signs and sends only
  through it; no public server is used
- For asset details and images: a local IPFS node. The simplest is
  [IPFS Desktop](https://docs.ipfs.tech/install/ipfs-desktop/): install it, open it, and
  leave it running (macOS 13 or newer). No settings need to change. Files stay
  reachable only while an IPFS node that holds them is running. Its Files page lists them
  under "DeFi Tome"; `python Tome/manage.py ipfs_files` checks that each one is pinned.

Without a node, pages open but balances, blocks and sending do not work. The node can be
on another computer in your network. The [operator runbook](.github/docs/OPERATOR_RUNBOOK.md)
lists the node settings it needs.

### Setup

```bash
git clone <repository-url>
cd DeFiTome

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env   # then review the values

cd Tome
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open `http://127.0.0.1:8000/`. After `git pull`, start `runserver` again: if the new code
needs a newer database, it saves a copy in `backups/` and updates the database first.

No Node.js build step is required. Configuration is loaded from environment
variables or a local `.env` file at the repository root. Useful settings include:

```ini
DJANGO_SECRET_KEY=replace-this-for-any-shared-environment
# Development only; use False on any shared machine
DJANGO_DEBUG=True

# Encrypts stored wallet secrets. Back it up: without it, wallets are lost.
WALLET_ENCRYPTION_KEYS=replace-with-a-fernet-key

# Emergency stop. The site starts on Testnet; an admin switches it to Mainnet in Settings
CHAIN_BROADCAST_PAUSED=False

# Your own testnet node; RPC_MAINNET_... does the same for mainnet
RPC_TESTNET_HOST=127.0.0.1
RPC_TESTNET_PORT=18819
RPC_TESTNET_USER=your-rpc-user
RPC_TESTNET_PASSWORD=your-rpc-password

# Optional local IPFS
IPFS_STORAGE_API_URL=http://localhost:5001/api/v0/
IPFS_GATEWAY_API_URL=http://localhost:8080/ipfs/

# Use a separate secret in shared or production-like environments
EVRMORE_AUTH_JWT_SECRET=replace-with-a-random-secret-of-at-least-32-bytes
EVRMORE_AUTH_CHALLENGE_EXPIRY_MINUTES=10
```

To offer Google and Discord sign-in, follow
[the setup steps](.github/docs/SOCIAL_SIGN_IN.md).

To sell for test bitcoin, run `python scripts/setup_lightning.py`, which installs a Lightning
node; see [the guide](.github/docs/LIGHTNING.md).

Network-specific RPC URL, scheme, path, datadir, and timeout settings are also
available in `Tome/Tome/settings.py`.

## Validation

Run the full Django suite from the repository root:

```bash
.venv/bin/python Tome/manage.py test
.venv/bin/python Tome/manage.py check
.venv/bin/python Tome/manage.py makemigrations --check --dry-run
python scripts/verify_rpc_cheatsheet.py
```

Run these before merging a change. They do not run automatically on GitHub. The
cheatsheet check needs a local node.

Run full swaps against a throwaway private node (about 30 seconds, nothing leaves
your machine):

```bash
.venv/bin/python scripts/e2e_regtest.py --evrmored /path/to/evrmored
```

To build Evrmore 1.1.0 on Ubuntu 24.04, first apply
`scripts/evrmore-1.1.0-ubuntu-24.04.patch` to its source.

To run the end-to-end scripts as with real coins, add `--mainnet` and use a node built with
`scripts/evrmore-mainnet-style-regtest.patch`. Its first lines say how.

Local-node transaction probes live in `scripts/`. They can sign or broadcast
transactions; inspect each script and its configured network before running it.

## Roadmap and Milestones

Roadmap status reflects repository implementation, not production readiness.

### Milestone 1: Application Foundation - Reached

- [x] Multi-app Django architecture and database migrations
- [x] Account, email, and EVRMore wallet authentication
- [x] Wallet creation, address management, balances, and transaction history
- [x] Mainnet/testnet RPC routing
- [x] Responsive dashboard, canonical URLs, and shared navigation system

### Milestone 2: Native Asset Infrastructure - Reached

- [x] Raw EVR and native asset transfer builders
- [x] Source-preserving EVR, asset, and authorization change
- [x] Mempool preflight and fee-floor validation
- [x] Asset issuance workspace and tracked asset inventory
- [x] IPFS media, asset metadata, and RIP-0010 address tags
- [x] Verified messaging-channel policy lifecycle

### Milestone 3: Testnet Trading Alpha - Reached, Hardening Continues

- [x] Unique-asset atomic offers with EVR settlement
- [x] Unique-asset atomic offers with fungible asset settlement
- [x] Funding locks, expiry, cancellation, and reconciliation records
- [x] Fungible market registry and order-book workflows
- [x] Limit, market, and stop-loss order paths
- [x] Messaging-channel publication gates for governed swap operations
- [x] Repeatable end-to-end scenarios on a private regtest node
- [ ] Record the same scenarios on the live testnet
- [x] Add broader failure-injection and recovery coverage
- [x] Publish operator runbooks and testnet release criteria

### Milestone 4: Security and Controlled Mainnet - Planned

- [x] Threat model of key custody and settlement
- [x] Security review of the threat model's open items
- [ ] Independent audit of transaction and authorization paths
- [x] Production secrets, database, backup, monitoring, and alerting plan
- [ ] Limited-value mainnet pilot with emergency pause procedures
- [ ] General mainnet availability after pilot acceptance criteria are met

### Milestone 5: Protocol Expansion - Future

- [ ] Harden liquidity and fee-distribution workflows
- [x] Validate decentralized price-feed and oracle assumptions
- [x] Harden lending, liquidation, and rate-market workflows
- [x] Stabilize versioned external API and developer SDK
- [ ] Add governance only after operational and security foundations mature

## Documentation

Maintainer references are collected in [`.github/docs/`](.github/docs/README.md):

- [Operator runbook](.github/docs/OPERATOR_RUNBOOK.md)
- [External API, version 1](.github/docs/API.md)
- [Testnet release criteria](.github/docs/TESTNET_RELEASE_CRITERIA.md)
- [Production plan](.github/docs/PRODUCTION_PLAN.md)
- [Threat model](.github/docs/THREAT_MODEL.md)
- [EVRMore command cheatsheet](.github/docs/commands-cheatsheet.md)
- [Asset type reference](.github/docs/EVRMORE_ASSET_TYPES.md)
- [Asset integration summary](.github/docs/ASSET_INTEGRATION_SUMMARY.md)
- [Asset security summary](.github/docs/SECURITY_SUMMARY.md)
- [NFT implementation notes](.github/docs/NFT_IMPLEMENTATION_COMPLETE.md)
- [RIP-0010 address metadata tags](.github/docs/RIP-0010_ADDRESS_METADATA_TAGS.md)

The application also serves its current API catalog at `/api/docs/`.

## Security

- Treat the default Django secret, `DEBUG=True`, SQLite, and permissive hosts as
  local-development defaults only.
- Never commit RPC credentials, wallet secrets, passphrases, API secrets, or
  production `.env` files.
- Point the `RPC_` settings only at nodes you run: private keys are sent to them when a
  transaction is signed.
- Preserve raw-transaction mempool preflight and source-change invariants when
  extending transaction code.
- Do not use this alpha with funds you cannot afford to lose.

## Contributing

Keep changes focused, add tests for behavioral changes, and run the validation
commands above. EVRMore transaction changes must use the existing RPC wrappers,
raw transaction helpers, local-node validation, and `testmempoolaccept` gate.
Internal implementation notes belong under [`.github/docs/`](.github/docs/README.md).
