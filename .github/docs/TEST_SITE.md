# Test site

Runs DeFi Tome on one computer: the site, separate Evrmore testnet and mainnet full nodes,
IPFS, scheduled jobs and daily backups. A public web address and the Discord bot are
optional. It starts on Testnet. Once an admin switches it to Mainnet in Settings, it sends real coins.

## 1. Install Docker

| System | What to install |
| --- | --- |
| Windows 10 or 11 | [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) |
| Mac (Apple or Intel chip) | [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/) |
| Linux | [Docker Engine](https://docs.docker.com/engine/install/) with the Compose plugin |

Docker Desktop is free for personal use. Plan for 8 GB of memory and substantial free disk:
the testnet and mainnet blockchains use separate persistent volumes, and mainnet sync can
take significant additional space. The testnet node release currently supports x86_64 Linux;
ARM64 hosts cannot build that node image.

## 2. Start it

Get the code with `git clone`, or download the ZIP from GitHub and extract all of it.

| System | Start |
| --- | --- |
| Windows | Double-click `test-site.cmd` |
| Mac | Double-click `test-site.command`. If macOS blocks it, open Terminal in the folder and run `sh test-site.sh` |
| Linux | `./test-site.sh` |

The first start downloads and builds everything, which takes several minutes. Then open
<http://localhost:8000>. Only this computer can open that address.

The first start also creates `deploy/.env` with this site's secrets. **Copy that file
somewhere safe now, away from the backups.** Without it, the wallets on the site cannot
be recovered.

## 3. Create your admin account and check the parts

Commands are typed in a terminal in the project folder. On Windows use `.\test-site.cmd`
(PowerShell does not find it without the `.\`), on Mac and Linux `./test-site.sh`:

| Command | What it does |
| --- | --- |
| `./test-site.sh admin` | Creates an administrator |
| `./test-site.sh status` | Shows what is ready and what is missing |
| `./test-site.sh logs` | Shows what is happening; add a part's name, such as `logs node` |
| `./test-site.sh node getpeerinfo` | Sends a command to the node |
| `./test-site.sh backup` | Makes a backup now |
| `./test-site.sh stop` | Stops everything and keeps all data |

The testnet service uses the Evrmore 2.0.0 testnet-only release; the mainnet service uses
the stable 1.1 release. Each node has its own chain data volume and RPC endpoint. The site
uses the node of the network it is on. To keep real coins from being sent even on Mainnet, set
`MAINNET_BROADCAST_ENABLED=False` in `deploy/.env` and start again. Query the mainnet node
with:

```bash
docker compose -f deploy/compose.yaml exec node-mainnet evrmore-cli -datadir=/data getblockchaininfo
```

Both nodes must sync before their balances and sends are available. Initial mainnet sync
can take a long time and use much more disk than testnet. To see how far each one is:

```bash
docker compose -f deploy/compose.yaml exec site python manage.py site_status --network mainnet
docker compose -f deploy/compose.yaml exec site python manage.py site_status --network testnet
```

The nodes connect to public Evrmore nodes by themselves and try again every minute until that
works, so nothing has to be opened in your router. The addresses they start with are in
`deploy/node/entrypoint.sh`: Evrmore's own seed servers did not answer on 30 December 2026, so
it also lists nodes that did. For testnet only one was found. The nodes also use an Evrmore node
that runs on the same computer outside Docker, if there is one, but do not need it.

If a node stays "connected to no other node", Docker shows it as `unhealthy`. Check its logs and
make sure outgoing TCP connections are allowed (mainnet port 8820, testnet port 18820). You can
also name other nodes yourself in `deploy/.env`, separated by commas, and start the site again:

```ini
MAINNET_PEERS=
TESTNET_PEERS=
```

Compare the testnet block number with the
[testnet explorer](https://evr-rpc-testnet.evrmorecoin.org/explorer).

## 4. Get test coins

We know of no faucet that gives out Evrmore test coins. The testnet can be mined on an
ordinary processor. Let the node mine into its own wallet once it is up to date, then send
the coins to your address on the site (**Portfolio > Receive**):

```bash
./test-site.sh node setgenerate true 1
./test-site.sh node getbalance
./test-site.sh node sendtoaddress YOUR_ADDRESS 1000
./test-site.sh node setgenerate false
```

The first command starts mining on one processor core and the last one stops it. How long
a block takes depends on how many others are mining. Mined coins count in the balance
after 100 more blocks, roughly 100 minutes. Do not mine straight to an address on the
site: it does not know that new coins must wait, and sending from it can fail meanwhile.

## 5. Switch on swaps

Swaps are refused until the site has a verified message channel. Sign in as the
administrator, with a wallet that holds at least 610 test EVR:

1. Create a main asset at `/wallet/portfolio/admin/assets/create/`. Choose **Broadcast**.
   It costs 500 EVR.
2. After about two minutes, select **Sync balance** in the portfolio.
3. At `/wallet/portfolio/admin/messaging-channels/`, choose that asset and keep the
   suggested values. It costs 100 EVR.
4. After about two minutes, activate it, with your asset's and your administrator's name:

   ```bash
   docker compose -f deploy/compose.yaml exec site python manage.py bootstrap_message_channels --channel-name "YOURASSET~SWAPFLOWV5" --admin-username YOU --system-username YOU
   ```

`status` then shows the swap channel as active.

## Open it to other people (optional)

Anyone with the address can sign up. The server holds the keys of every wallet on it, so
tell people it is a test and keep the computer itself secure. The site is offline while the
computer is off or asleep.

### With your own domain

The domain's DNS must be on [Cloudflare](https://www.cloudflare.com/), whose free plan is
enough. A tunnel then connects the site from any computer or server, without opening
anything in the router and without a certificate to manage.

1. In the [Cloudflare dashboard](https://dash.cloudflare.com/), go to **Networking >
   Tunnels**, create a tunnel named `defitome` and choose **Docker**. Copy only the long
   token at the end of the command it shows. Treat it like a password.
2. In `deploy/.env`, set these three values. Add a line if it is missing:

   ```ini
   COMPOSE_PROFILES=domain
   PUBLIC_HOST=example.com
   CLOUDFLARE_TUNNEL_TOKEN=the-token
   ```

3. Start the site again. The tunnel shows as **Healthy** in Cloudflare.
4. Open your domain in the dashboard and go to **DNS > Records**. Delete the **A**, **AAAA**
   and **CNAME** records whose name is the bare domain, because they point to the old page.
   Leave every **MX** and **TXT** record, which your email needs.
5. Back in the tunnel, add a route of type **Published application**. Leave the subdomain
   empty, pick your domain, and enter `http://site:8000` as the service URL. Cloudflare
   creates the DNS record.
6. Under **SSL/TLS > Edge Certificates**, turn on **Always Use HTTPS**.
7. To send `www` to the bare domain, keep a proxied `www` record and add the rule template
   **Redirect from WWW to root** under **Rules**.

If the page does not open, run `./test-site.sh logs domain`.

#### Without Docker

A copy you run with Python can use the same tunnel, but the node and IPFS are then yours to run.
The scheduled jobs and a daily backup run beside the site. They write to `jobs.log` and
`backups/` in the project folder. The site reads the blockchain only through your own Evrmore node, so
fill in the `RPC_` settings in `.env`. The site starts on Testnet; an admin
switches it to Mainnet in Settings, unless `.env` says `MAINNET_BROADCAST_ENABLED=False`.

1. Run `pip install -r requirements.txt`, then, in place of `manage.py runserver`:

   ```bash
   python scripts/public_site.py example.com
   ```

   `runserver` with debug on must not be public. The script serves the site with debug off
   and adds any missing secrets to `.env`, after a backup. Existing wallets stay readable,
   and `manage.py runserver` still works for local use while the script is stopped.
2. On the same computer, install `cloudflared` (`brew install cloudflared` on a Mac) and
   set `CLOUDFLARE_TUNNEL_TOKEN` in `.env` to your tunnel's token. The script then starts
   the tunnel with the site and stops it with the site. What `cloudflared` says is in
   `tunnel.log`. If you already installed `cloudflared` as a service, you can leave it running.
3. Set the service URL of the tunnel's route to `http://localhost:8000`.

### With a free address

[Tailscale](https://tailscale.com/) gives the site a free, permanent `https` address
without a domain or router changes. Its free plan is for non-commercial use.

1. Create a Tailscale account. On its **DNS** page, turn on **MagicDNS** and **HTTPS
   Certificates**. New accounts allow Funnel by default; if yours does not, follow
   [these steps](https://tailscale.com/docs/features/tailscale-funnel).
2. In `deploy/.env`, set `COMPOSE_PROFILES=public` and start the site again.
3. Run `./test-site.sh logs public`, open the sign-in link it shows and approve the
   machine. In the Tailscale admin page, choose **Disable key expiry** for it, or it goes
   offline after 180 days.
4. Copy its full name, such as `defitome.tail1234.ts.net`, into `PUBLIC_HOST` in
   `deploy/.env` and start the site again. The first visit can take a minute.

## Discord bot (optional)

1. Create an application and bot in the
   [Discord Developer Portal](https://discord.com/developers/applications). Under **Bot**,
   turn on all three **Privileged Gateway Intents**, or the bot cannot start.
2. In `deploy/.env`, set `DISCORD_BOT_TOKEN`. Start the site again.

Every start gets the newest version of the bot from the
[Evrmore-Bot repository](https://github.com/git-infinianti/Evrmore-Bot), so there is nothing to
download by hand. If that fails, the version from last time runs, and the site starts either way.
The bot's wallets are kept in the volume `defitome_bot-data`, which updates do not touch. Stopping
the site stops the bot. To run the site without it, empty `DISCORD_BOT_TOKEN` and start again.

Run the bot in one place only: two copies with the same token both answer in Discord.

The bot uses the network the site is on. When an admin switches it in Settings, the bot restarts
itself on the other node within a minute. On Mainnet it sends real coins. It sends coins only while
the site allows it, so `MAINNET_BROADCAST_ENABLED=False` in `deploy/.env` stops the bot too.

The link between the bot and the site is already set up. The bot's channel is in
`configuration.json` in the Evrmore-Bot repository. To run your own copy of the bot, set
`BOT_SOURCE` in `deploy/.env` to its folder.

## Verification emails (optional)

Until this is set up, the site only prints its emails in the logs, so nobody receives them. It
can send them from a Gmail or Google Workspace address:

1. Turn on [2-Step Verification](https://myaccount.google.com/signinoptions/two-step-verification)
   for that Google account.
2. Create an [app password](https://myaccount.google.com/apppasswords). The normal password
   does not work here.
3. In `deploy/.env`, set these two values. Type the 16 letters without the spaces, and add a line
   if it is missing:

   ```ini
   EMAIL_HOST_USER=you@example.com
   EMAIL_HOST_PASSWORD=abcdefghijklmnop
   ```

4. Start the site again, then send yourself a test. If it fails, it says why:

   ```bash
   docker compose -f deploy/compose.yaml exec site python manage.py check_email you@example.com
   ```

People who signed up earlier can ask for a new email in **Settings**. The link in an email uses
the address the person had open, so sign up at your public address, not at `localhost`.

Keep `EMAIL_HOST=smtp.gmail.com` with an app password. Google's relay, `smtp-relay.gmail.com`, only
takes computers and senders that are allowed in the Google Admin console, and hangs up on others.

For another mail provider, also set `EMAIL_HOST`, and `EMAIL_PORT` if it is not 587. Port 465 needs
`EMAIL_USE_SSL=True` and `EMAIL_USE_TLS=False`. If the user name is not an email address, set the
sender in `DEFAULT_FROM_EMAIL`. A copy without Docker uses the same names in the main `.env`; if
that file has an `EMAIL_BACKEND` line, empty it. To test it, run
`python Tome/manage.py check_email you@example.com`.

## Google and Discord sign-in (optional)

Set `PUBLIC_HOST` first, then follow [the steps](SOCIAL_SIGN_IN.md) and put the four
values in `deploy/.env`. The return addresses are
`https://YOUR_PUBLIC_HOST/user/social/google/callback/` and
`https://YOUR_PUBLIC_HOST/user/social/discord/callback/`.

## Selling for test bitcoin (optional)

Add `lightning` to the profiles and set `LIGHTNING_NETWORK=signet` in `deploy/.env`, then follow
[the steps](LIGHTNING.md#with-docker).

## Where to run it

Prices checked on 27 December 2026, before tax. All of them run the same setup.

| Where | Cost per month | Good to know |
| --- | --- | --- |
| Your own computer | Electricity: about $1.40 at 10 W, $6.80 at 50 W ([18.64 cents/kWh](https://www.eia.gov/electricity/monthly/epm_table_grapher.php?t=epmt_5_3)) | The site is offline when the computer is off or asleep |
| [Oracle Always Free](https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm) | $0 for 2 ARM cores and 12 GB | Needs a payment card to sign up, is often out of capacity, and may take back idle servers |
| [OVHcloud VPS-1](https://us.ovhcloud.com/vps/) | From $4.54 for 4 GB and 40 GB of disk | Always on. The lowest price can need a longer commitment |
| [Hetzner CX23](https://www.hetzner.com/cloud/cost-optimized) | €5.99 for 4 GB and 40 GB of disk | Shown as sold out when checked |

Start on your own computer. To move later, stop the site, then move `deploy/.env` and the
Docker volumes `defitome_site-data` and `defitome_bot-data`. The rest is downloaded again,
except files people uploaded, which are in `defitome_ipfs-data`.

## Backups and updates

- Backups are made daily into `deploy/backups/` and kept for 14 days. They cover the
  site's and the bot's databases, but not `deploy/.env` or uploaded files.
- To restore, follow the [operator runbook](OPERATOR_RUNBOOK.md#restore).
- To update, get the new code into the same folder and start again. With a new ZIP, copy
  `deploy/.env` over from the old folder first.
- To stop all sending in an emergency, set `CHAIN_BROADCAST_PAUSED=True` in `deploy/.env`
  and start again.

## What has been checked

Site, jobs, node, IPFS and backups were run together on Linux with the released Evrmore
1.1.0 node on a private chain: sign-up, wallet, sending, upload, swap channel, restart.
The Windows and Mac start files were run on Linux with stand-ins. The Discord bot was
downloaded, built, updated and stopped with real Docker on Linux, without a real token. Not yet tried:
the live testnet, a real Windows or Mac computer, Cloudflare, Tailscale, and real Discord.

### Optional faster chain reconciliation

ZeroMQ notifications are disabled by default. See the [operator runbook](OPERATOR_RUNBOOK.md#optional-private-zeromq-notifications) for the private Docker wiring, opt-in, fallback and verification. No host ZMQ port is required.

### Public EVR/USD price reference

The header shows the real-world market price of Evrmore (EVR) on both mainnet
and testnet. This is informational only: testnet assets have no market value,
and the reference does not participate in swaps, loans, valuations, rewards,
or payments. The scheduled jobs refresh the same snapshot every ten minutes,
even when neither node is available. No API requests are made while rendering
pages. If necessary, refresh manually with `python Tome/manage.py refresh_evr_price`.

The job requests [CoinMarketCap's public quotes API](https://coinmarketcap.com/api/documentation/pro-api-reference/keyless-public-api/)
for Evrmore (CMC ID 31424) and [CoinGecko's simple price API](https://docs.coingecko.com/demo/reference/simple-price)
for `evrmore`, in USD. Optional `CMC_PRO_API_KEY` and `COINGECKO_DEMO_API_KEY`
can be set in `deploy/.env` (Docker) or the local environment if the providers
require authentication or higher limits. Never expose them in client code.
The two quotes and their source timestamps are displayed; fresh quotes are
averaged, unless they differ by more than 10%, in which case the range is
shown. A single fresh quote is labeled as such. Quotes older than 30 minutes
are labeled stale and excluded from the current reference. An unavailable
provider never becomes a zero price. A failed poll preserves the prior quote
and the timestamp until it becomes stale. All web workers read the same
`evr-usd-price.json` snapshot beside the site database, written atomically.
