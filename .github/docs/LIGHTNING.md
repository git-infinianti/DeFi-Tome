# Selling for bitcoin over Lightning

People can sell Evrmore assets for bitcoin at `/lightning/`. It follows
[EvrLight](https://github.com/EvrmoreOrg/EvrLight), a way to trade an Evrmore asset against a
Lightning payment so that either both change hands or neither does. The
[Lightning Network](https://lightning.network/) sends small bitcoin payments in seconds.

**Test networks only.** Real bitcoin cannot be chosen. The code has not been audited.

## How a sale works

1. The buyer's side makes up a secret and gives the seller only its fingerprint.
2. The seller sends a payment request (an invoice) tied to that fingerprint. The buyer pays,
   but the seller's node only **holds** the payment. It cannot be accepted without the secret.
3. The seller locks the asset, with a little EVR for fees, at a special Evrmore address. The
   buyer can collect it with the secret. After a deadline, only the seller can take it back.
4. Collecting shows the secret on the blockchain. The seller's node uses it to accept the payment.

If the buyer never collects, the asset goes back to the seller and the payment to the buyer.

## Who holds what

| | |
| --- | --- |
| This site | The Evrmore keys of its users, for buyers here the secret, and a key to the seller's node that can make and accept payments but not spend |
| The seller's Lightning node | The bitcoin from sales |
| The buyer's Lightning wallet | The buyer's bitcoin, until the payment is accepted |

Buyer and seller need not trust each other. Both trust this site while they use it: whoever
runs it holds the keys and the secrets. The site and the seller's node must also stay on during
a sale, or a deadline can pass. The [threat model](THREAT_MODEL.md) covers the wallets.

## Set up

The Evrmore testnet node needs `spentindex=1` in its `evrmore.conf`, next to `txindex`, `addressindex`
and `assetindex`. After adding it, start the node once with `-reindex`, which can take hours. Without
it the site refuses to sell. The Docker setup has it already.

In the project folder, with the site's Python environment switched on:

| System | Commands |
| --- | --- |
| Mac, Linux | `source .venv/bin/activate`, then `python scripts/setup_lightning.py` |
| Windows | `.venv\Scripts\activate`, then `python scripts\setup_lightning.py` |

The script installs missing Python packages, then the Lightning node program
[LND](https://github.com/lightningnetwork/lnd) into `.defitome/lightning` in your home folder,
after checking its checksum. It shows **24 words once: write them down on paper**. Then it adds
the `LIGHTNING_` lines to `.env` and keeps the old file in `backups/`. Restart the site
afterwards. Sales on a staff account use this node.

No Bitcoin node is needed. LND follows the network with a built-in light client, and accepts
connections only from this computer. Running the script again never replaces the wallet.

| Command after `setup_lightning.py` | What it does |
| --- | --- |
| `start`, `stop` | Runs or stops the node. **Run `start` after every restart of the computer** |
| `status` | Up to date? Channels? How much can be received? |
| `address` | Where to send test bitcoin |
| `connect`, `open` | Connects to another node, or opens a channel after asking |
| `check` | Tests each part and names what is wrong |

### Which test network

The script uses **signet**. Buyer and seller must be on the same one.

- **signet**: a block about every ten minutes. This matters, because a held payment has a
  deadline counted in blocks. It also had the most Lightning nodes of the newer networks: about
  190, against 25 on testnet4, in a count by the
  [EvrLight Desktop](https://github.com/cdonnachie/evrlight-desktop) project in November 2026.
- **testnet4** (`--network testnet4`): uneven blocks and few nodes.
- **testnet** (`--network testnet`, also called testnet3): the EvrLight reference demo and the
  Phoenix test wallet use this one, so choose it to trade with them. Its light client has to read
  over 5 million blocks first, coins are hard to get, and blocks can arrive in sudden bursts that
  use up a deadline. Try it only with that in mind.

Each network has its own wallet and channels.

## Room to receive

This is the hardest part. Lightning payments travel through **channels**: sums of bitcoin shared
between two nodes. You can receive only as much as the *other* side of your channels holds, so a
new node cannot be paid at all.

1. Run `address` and send test bitcoin there from one of the faucets it lists. They often give only
   1,000 to 10,000 sats (a sat is a tiny part of a bitcoin) at a time, have limits per day, and
   are sometimes empty. The coins show after the next block.
2. Collect at least 50,000 sats. Fees and reserves take a large share of a smaller channel.
3. Choose a node with a public address at
   [mempool.space/signet/lightning](https://mempool.space/signet/lightning) and open a channel.
   `--give` hands part of it to that node for good, which is your room to receive:

   ```bash
   python scripts/setup_lightning.py open KEY@HOST:PORT --sats 100000 --give 50000
   ```

4. After about an hour, `status` shows how much you can receive.

Or ask someone with a node on the same network to open a channel **to** you. Your node takes no
connections from outside, so run `connect` with their address first and give them the key that
`status` shows.

The buyer's wallet must be able to reach your node through its own channels. A channel directly
between the two of you is the surest way to try it. Every sale uses up room. Paying someone from
your node gives it back. We found no service that sells room to receive on these networks.

## Sell with your own node

Anyone else who wants to sell connects their own LND at `/lightning/node/`:

- It must be on a Bitcoin test network, with room to receive.
- Its REST address must be reachable from the internet with `https://`. Private addresses are refused.
- Make a key that can only handle invoices. Never use `admin.macaroon`, which can spend.
  Replace `signet` if your node uses another network:

  ```bash
  lncli --network=signet bakemacaroon invoices:read invoices:write info:read
  ```

- Paste the contents of `tls.cert` too, unless the address has an ordinary web certificate.

## Share offers with other EvrLight apps

This is off by default. To turn it on:

```bash
python scripts/setup_lightning.py --relay wss://nostr4evr.evrmorecoin.org
```

That is the relay of the EvrLight reference demo. Only offers whose seller chooses it are shared.
**Shared offers are public**, and relays may keep them. The offers of others appear on the
site too, but a payment works only if both sides use the same Bitcoin test network.
`--relay off` turns it off again.

## When something goes wrong

| What happened | What to do |
| --- | --- |
| "The Lightning node is not running" | Run `start`. The computer probably restarted |
| Still catching up for more than an hour | Check the internet connection, then `stop` and `start` |
| The buyer's payment fails at once | Compare networks, then check `status` for room to receive |
| The payment hangs | Normal while the seller locks the asset. It returns by itself if the sale stops |
| The buyer never collects | Wait. After the deadline the site takes the asset back. Keep the site running |
| "Needs attention" on a sale | The asset was collected, but the payment was not accepted in time. The trade cannot be undone. If the node was away for a day, look for the payment there first |
| The disk is lost | The 24 words restore only coins outside channels. For those inside, also keep a recent copy of `channel.backup` from `.defitome/lightning/signet/data/chain/bitcoin/signet/` |

Do not delete the `.defitome` folder while a sale is open. A sale stays on the node it started
with, so keep that node running until the sale is over, even after connecting another one.

## With Docker

For a site started with `test-site.cmd` or `test-site.sh`. In `deploy/.env`, set these values, and
keep the parts you already use, such as `COMPOSE_PROFILES=domain,lightning`:

```ini
COMPOSE_PROFILES=lightning
LIGHTNING_NETWORK=signet
```

Start the site again, then create the wallet once and write its words down:

```bash
docker compose -f deploy/compose.yaml run --rm lightning-setup
```

Add `status`, `address`, `connect` or `open` to that command for the rest. To share offers, set
`EVRLIGHT_RELAYS` in `deploy/.env`. The daily backups do not include the Lightning wallet, which is
in the Docker volume `defitome_lightning-data`.

## Test it all on private networks

This runs whole sales on throwaway Evrmore and Bitcoin networks. Nothing leaves the computer:

```bash
python scripts/e2e_lightning.py --evrmored PATH --lnd PATH --btcd PATH
```

The three paths point to the [Evrmore](https://github.com/EvrmoreOrg/Evrmore), LND and
[btcd](https://github.com/btcsuite/btcd) programs.

## What has been checked

Whole sales, with real Lightning payments on private networks, on Evrmore 1.1.0 and the 2.0.0 testnet
build: normal ones, ones that stop halfway, and attempts to cheat either side.

On Linux: download, wallet, keys, `.env`, restart, and the Docker node; and on a private Bitcoin
network, with the same light client, funding, opening a channel and being paid. Not yet tried: the
setup on Mac and Windows, and the public test networks and their faucets.
