# Selling for bitcoin over Lightning

People can buy and sell Evrmore assets for bitcoin wherever the site trades them: under Swaps, in Markets,
in the arcade for the coins of its games, in the coin pools and on the page of each asset. It follows
[EvrLight](https://github.com/EvrmoreOrg/EvrLight), a way to trade an Evrmore asset against a
Lightning payment so that either both change hands or neither does. The
[Lightning Network](https://lightning.network/) sends small bitcoin payments in seconds.

On testnet this uses test bitcoin, and on mainnet **real bitcoin**. Each has its own Lightning node,
addresses, offers and balances, and the site refuses a node, an address or a payment request of the other
kind. The code has not been audited. See [Real bitcoin](#real-bitcoin) before you use it on mainnet.

## How a sale works

1. The buyer's side makes up a secret and gives the seller only its fingerprint.
2. The seller sends a payment request (an invoice) tied to that fingerprint. The buyer pays,
   but the seller's node only **holds** the payment. It cannot be accepted without the secret.
3. The seller locks the asset, with a little EVR for fees, at a special Evrmore address. The
   buyer can collect it with the secret. After a deadline, only the seller can take it back.
4. Collecting shows the secret on the blockchain. The seller's node uses it to accept the payment.

If the buyer never collects, the asset goes back to the seller and the payment to the buyer.

A block can still be replaced shortly after it appears. So the buyer's side shows the secret only once the
asset is a few Evrmore blocks deep, which are about a minute apart: 3 blocks up to 100,000 sats, 10 up to
1,000,000 and 30 above that. The seller's side waits as long before it lets a payment go back. This is the same
on both networks.

When an admin switches the site to the other network, sales that are open are still finished on their own.
Keep both nodes running until then.

## Who holds what

| | |
| --- | --- |
| This site | The wallets of its users, with their Evrmore and bitcoin, for buyers here the secret, and the bitcoin from sales until the seller moves it to their wallet |
| The seller's own Lightning node, if they connected one | The bitcoin from their sales. The site's key to it can make and accept payments but not spend |
| The buyer's Lightning wallet | The buyer's bitcoin, until the payment is accepted |

Buyer and seller need not trust each other. Both trust this site while they use it: whoever
runs it holds the keys and the secrets. The site and the seller's node must also stay on during
a sale, or a deadline can pass. The [threat model](THREAT_MODEL.md) covers the wallets.

## Who pays for what

| Cost | Paid by |
| --- | --- |
| Evrmore fee for putting items up for sale | The seller, from their wallet |
| Evrmore fee for locking the item | The seller, out of the EVR that is held with the offer |
| Evrmore fee for collecting it | A buyer on this site: the seller's held EVR. A buyer from another app: the 1 EVR that comes along |
| Evrmore fee for taking it back | The seller, out of the held EVR |
| Evrmore fee for sending back what is left | The seller, out of the held EVR |
| Lightning fee for the payment | The buyer's wallet app |
| Bitcoin fee for a payout, or for sending bitcoin | Whoever moves the bitcoin |
| Opening and closing channels of the site's node | The operator, helped by the 1% from sellers who use it |

### Where items wait

Putting something up for sale moves it, with 1 EVR, from the seller's wallet to an address of the site
that serves this offer only. Sales pay their fees from that EVR. When it runs low, the seller's wallet adds what
is missing. When the offer is sold out or taken down, everything left goes back to the seller's wallet.

A buyer on this site leaves the EVR from the lock with the offer. A buyer from another EvrLight app
keeps the 1 EVR that comes with the item, because the shared rules of EvrLight promise it to them.

Offers made before this was added stay in the seller's wallet until they end.

## Paying sellers

Anyone can sell without setting anything up. The site's own node receives the bitcoin, and the site
owes it to the seller. Under **Swaps → My swaps** they see the amount and move all of it, from
1,000 sats, to the bitcoin address in their wallet.

- **The seller pays the network fee**, usually about 300 sats in test bitcoin. With real bitcoin it
  follows what the network asks at that moment. It is taken from the amount, and shown before they agree.
- **The site keeps 1% of each sale**, rounded up to a whole sat, towards the cost of the node's channels.
  Change it with `LIGHTNING_UPKEEP_PERCENT` in `.env`; 0 turns it off. A listing keeps the rate it was
  made with. Sellers with their own node pay nothing, because the site's node does no work for them.
- Payouts are ordinary Bitcoin payments from the node's coins **outside** channels, but sales arrive
  **inside** channels. So the node needs coins of its own as well. If it has too few, the seller is
  told to try later and keeps the full balance. Use **Move bitcoin to the node** to add some.
- A payout is a raw transaction. The site chooses the coins, the node signs, and the site checks and
  saves the result before sending it. If an answer gets lost, it sends the same transaction again, so
  nobody is paid twice.
- Staff see on the bitcoin page how much belongs to sellers. `open` refuses a channel that would
  leave less than that. With Docker it can't check and only reminds you.
- Sales of staff accounts are not counted: that bitcoin stays in the node.

## Bitcoin in every wallet

Once the site's Lightning node runs, the **Wallet** page shows each account its own bitcoin
address, with the balance, past payments and a form to send. This is ordinary bitcoin, not
Lightning: coins are ready after one block, about ten minutes on signet and with real bitcoin.

- The address comes from the account's 12 or 24 wallet words, made with
  [hdwallet](https://github.com/hdwallet-io/python-hdwallet) on the usual path: `m/84'/1'/0'/0/0`
  for test bitcoin and `m/84'/0'/0'/0/0` for real bitcoin. Another wallet app with the same words, and the same extra passphrase if
  there is one, finds the same coins.
- The page shows the network fee before anything is sent. Test bitcoin always costs 2 sats per byte. For real
  bitcoin the node says what it takes to be in a block within about an hour. If that goes up after the
  page was opened, nothing is sent and the new fee is shown. Above 200 sats per byte the site waits.
- The site signs payments itself. The Lightning node only watches the address and passes signed
  payments on. It cannot spend these coins.
- Staff also see **Move bitcoin to the node**, because the node needs coins of its own to open channels.
- The node sees only payments that arrive after an address was first shown. A node restored from
  its 24 words starts with an empty list, so it can miss coins that arrived before. The coins are
  still safe, and the wallet words still reach them.
- Replacing a wallet gives a new address. Send the bitcoin away first, on both networks.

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
afterwards. Everyone sells through this node.

The site gets three keys to the node: one for sales, one to watch the bitcoin addresses on the Wallet
page, and one to pay sellers. **The last one can spend the node's coins outside channels**, so whoever
controls the site can too. **If only staff can sell on your site, run the script once more**, run
`python Tome/manage.py migrate`, and restart the site. That adds the missing key and leaves the wallet alone.

No Bitcoin node is needed. LND follows the network with a built-in light client, and accepts
connections only from this computer. Running the script again never replaces the wallet.

| Command after `setup_lightning.py` | What it does |
| --- | --- |
| `start`, `stop` | Runs or stops the node, or both if you have a mainnet one too. **Run `start` after every restart of the computer** |
| `status` | Up to date? Channels? How much can be received? |
| `address` | An address of the node itself, made by LND. The one on the Wallet page is easier |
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

1. Open **Wallet** on the site with a staff account, copy the test bitcoin address, and paste it into
   one of the faucets listed on the test bitcoin page. They often give only 1,000 to 10,000 sats
   (a sat is a tiny part of a bitcoin) at a time, have limits per day, and are sometimes empty.
   The coins show after the next block.
2. Collect at least 50,000 sats, since fees and reserves take a large share of a smaller channel.
   Then use **Move bitcoin to the node** on the same page, and wait for the next block.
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

## Real bitcoin

Without a node for it, the site works on mainnet as before, and bitcoin is "not set up yet" there. To add one:

1. The Evrmore **mainnet** node needs the same `spentindex=1` and `-reindex` as the testnet one.
2. Run `python scripts/setup_lightning.py --network mainnet`. It asks first, shows **24 new words**, and adds the
   `LIGHTNING_MAINNET_` lines to `.env`. Restart the site. The test node keeps its own wallet, folder, ports and
   settings, and both can run at once. **Add `--network mainnet` to every other command** for this
   node, such as `status`, `open` and `check`. Only `start` and `stop` handle both by themselves.
3. Let it catch up, which can take hours the first time. `check` should also name the network fee. LND asks
   `nodes.lightning.computer` for it, the source from LND's own example settings. While that can't be
   reached, the site sends no bitcoin.
4. Switch the site to mainnet, open **Wallet** with a staff account, and send real bitcoin to the address there. Then use
   **Move bitcoin to the node**. The node also needs some outside its channels, to pay sellers.
5. Get room to receive. `open KEY@HOST:PORT --sats 200000` lets you **send** first. **Do not use `--give` here**: it gives
   real bitcoin away. To receive, either pay someone from the node, or buy room from another node. LND's
   guide lists [the ways to do that](https://docs.lightning.engineering/the-lightning-network/liquidity/how-to-get-inbound-capacity-on-the-lightning-network).

What to know before you put money in:

- **Whoever controls the site or its computer can spend this bitcoin.** Keep only what you need there.
- The computer and the node have to stay on. If the node is away for days, a dishonest channel partner could take
  bitcoin that isn't theirs. Choose large, well-known nodes.
- **Copy `channel.backup`** to another place after opening a channel. It is in
  `.defitome/lightning/mainnet/data/chain/bitcoin/mainnet/`. The 24 words alone don't restore channels.
- Payments below about 400 sats are too small to be protected if a channel closes in the middle of one.
- A payment sent with a low fee can wait long when fees rise. The site can't raise the fee afterwards.
- EvrLight Desktop only trades on test networks so far, so on mainnet offers reach only other copies of this site.
- `MAINNET_BROADCAST_ENABLED=False` in `.env` also stops sending bitcoin. Sales that are open can then miss their
  deadline, so use it for emergencies.

With Docker, only the test node is set up.

## Sell with your own node

Nobody needs this. Someone who prefers that the bitcoin never passes through the site can connect
their own LND at `/lightning/node/`:

- It must be on a Bitcoin test network while the site is on testnet, and on the main one while it is on
  mainnet, with room to receive. Each network has its own connection.
- Its REST address must be reachable from the internet with `https://`. Private addresses are refused.
- Make a key that can only handle invoices. Never use `admin.macaroon`, which can spend.
  Replace `signet` if your node uses another network:

  ```bash
  lncli --network=signet bakemacaroon invoices:read invoices:write info:read
  ```

- Paste the contents of `tls.cert` too, unless the address has an ordinary web certificate.

## Share offers with other EvrLight apps

This is on by default, through the relays in [SHARED_SWAPS.md](SHARED_SWAPS.md#the-relays): `wss://nostr4evr.evrmorecoin.org`, the relay
[EvrLight Desktop](https://github.com/cdonnachie/evrlight-desktop) uses too. The others carry offers between copies of this site while that one is down. Offers made there show
up under Swaps and Markets, and offers made here show up there. **Shared offers are public**, and
relays may keep them. Sellers see a box for it, which is ticked, when they make an offer. For an
older offer, "Show it outside this site" is under My offers.

- An offer from outside is shown only if it is signed and well formed, is less than 15 minutes old, is
  not taken or withdrawn, and names an asset this site's own Evrmore node knows. Nobody can check
  beforehand that the seller has it. The payment returns if it doesn't arrive.
- Offers made on testnet and on mainnet are kept apart, because they name another Evrmore network.
- An offer doesn't say which Bitcoin test network its seller uses, and a payment works only if both
  sides use the same one. This site sets up signet. EvrLight Desktop offers signet and testnet4.
- Offers of others are not sent out again. Their app does that itself every 5 minutes, and one that
  went quiet can't be bought, because its seller has to answer.

To use other relays, or none:

```bash
python scripts/setup_lightning.py --relay wss://relay.example.com
python scripts/setup_lightning.py --relay off
```

Without the setup script, set `EVRLIGHT_RELAYS` in `.env`. Swaps for EVR and coins travel the same
way between copies of this site: see [SHARED_SWAPS.md](SHARED_SWAPS.md).

## When something goes wrong

| What happened | What to do |
| --- | --- |
| "The Lightning node is not running" | Run `start`. The computer probably restarted |
| Still catching up for more than an hour | Check the internet connection, then `stop` and `start` |
| The buyer's payment fails at once | Compare networks, then check `status` for room to receive |
| The payment hangs | Normal while the seller locks the asset. It returns by itself if the sale stops |
| The buyer never collects | Wait. After the deadline the site takes the asset back. Keep the site running |
| "The site does not have enough coins ready" | Add coins with **Move bitcoin to the node**, or wait for the next block after another payout |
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

Add `status`, `address`, `connect` or `open` to that command for the rest. To stop sharing
offers, set `EVRLIGHT_RELAYS=off` in `deploy/.env`. The daily backups do not include the Lightning wallet, which is
in the Docker volume `defitome_lightning-data`.

## Test it all on private networks

This runs whole sales on throwaway Evrmore and Bitcoin networks. Nothing leaves the computer:

```bash
python scripts/e2e_lightning.py --evrmored PATH --lnd PATH --btcd PATH
```

Add `--mainnet` to run the same as with real coins, on private networks too. That needs an Evrmore node built with
mainnet's addresses, which `scripts/e2e_regtest.py` explains.

The three paths point to the [Evrmore](https://github.com/EvrmoreOrg/Evrmore), LND and
[btcd](https://github.com/btcsuite/btcd) programs.

## What has been checked

Whole sales, with real Lightning payments on private networks, on Evrmore 1.1.0 and the 2.0.0 testnet
build: normal ones, ones that stop halfway, and attempts to cheat either side.

On Linux: download, wallet, keys, `.env`, restart, and the Docker node; and on a private Bitcoin
network, with the same light client, funding, opening a channel and being paid. There too, test bitcoin was
received in a site wallet, sent on, and moved to the node to open a channel. The same whole sales and payments
ran in mainnet mode on private networks. The setup of a mainnet node ran up to its first contact with
other nodes.

**Not yet tried**: real bitcoin on the real network, the setup on Mac and Windows, and the public test
networks and their faucets.
