# Production plan: secrets, database, backups, monitoring and alerts

Written by Claude on 2027-01-01 for milestone 4, from `deploy/compose.yaml`, `deploy/jobs.py`, `Tome/Tome/settings.py`
and the [operator runbook](OPERATOR_RUNBOOK.md). It says what the site does today, what has to change before real
coins, and which choices are the owner's. The [testnet release criteria](TESTNET_RELEASE_CRITERIA.md) say how each
step is checked.

## Where things stand

| Area | Today | Enough for Testnet | Before Mainnet |
| --- | --- | --- | --- |
| Secrets | `deploy/.env` on the host, made by `test-site.sh`; the site refuses to start without them | Yes | A file only root can read, kept apart from the backups, and a rotation drill |
| Database | SQLite in the `site-data` volume, shared by the site and the jobs | Yes | PostgreSQL, or SQLite with the limits below written down and accepted |
| Backups | A copy of each database every day in `deploy/backups`, kept 14 days, folders only the owner can read | Yes | A second copy off the host, encrypted, and a restore rehearsal within an hour |
| Monitoring | Container health checks and alert emails for stuck payments, stopped jobs, late backups, the node, loans without prices and a paused site | Yes | Someone named who reads them, and a check from outside the host |
| Pause | An admin's switch in Settings (no restart) and `CHAIN_BROADCAST_PAUSED` in `.env` | Yes | A rehearsed pause, with the steps in the runbook |

## Secrets

What they are: `DJANGO_SECRET_KEY`, `EVRMORE_AUTH_JWT_SECRET`, `WALLET_ENCRYPTION_KEYS`, `RPC_PASSWORD`, the email
password, the OAuth secrets, `COMPANION_BOT_KEY` and the Lightning macaroons.

1. Keep `deploy/.env` at mode 600, owned by the account that runs Docker, and never in the repository or a backup
   folder. Check with `ls -l deploy/.env`.
2. Keep a copy of `WALLET_ENCRYPTION_KEYS` offline, apart from the database backups: a password manager entry or
   paper in a safe. The database and the keys together control every wallet, and either alone restores nothing.
3. Rotate `WALLET_ENCRYPTION_KEYS` once on a copy of real data before Mainnet, following "Encryption key rotation"
   in the runbook, and open three wallets afterwards.
4. Change `RPC_PASSWORD` and the email password when anyone with access leaves.
5. Later, with a separate signing service (see the key custody write-up), the wallet keys leave this host
   altogether. Until then, whoever controls the host controls the wallets.

## Database

SQLite works for one host with few writers: the site waits up to 20 seconds for the jobs, and backups use SQLite's
own copy, which is safe while the site runs. Its limits: one host only, writes take turns, and a full disk stops
everything.

Choice for the owner: **PostgreSQL before Mainnet** (needed for more than one app server or a managed database with
point-in-time restore), or **SQLite on one host**, accepted in writing with these limits. Moving would take:

1. A `postgres` service in `deploy/compose.yaml` with its own volume and password in `.env`.
2. `DATABASES` read from a `DATABASE_URL` setting, with SQLite kept as the default for the test site.
3. The transaction settings checked again: the site relies on SQLite's `IMMEDIATE` mode in places where two
   requests could change the same row.
4. `jobs.py` backing up with `pg_dump` instead of SQLite's copy.
5. The full test suite and `scripts/e2e_regtest.py` run against PostgreSQL.

## Backups

Today: every day `jobs.py` copies each database into `deploy/backups/YYYY-MM-DD/` and keeps 14 days. Staff get an
email when a backup fails or is more than 26 hours old.

1. Copy each day's folder off the host, encrypted (for example `restic` or `age` to another computer or a storage
   bucket). The owner chooses where.
2. Keep 14 daily, 8 weekly and 12 monthly copies off the host.
3. Rehearse "Restore" from the runbook on a clean machine every quarter, and once before Mainnet, within an hour.
   Record the date, the backup used and how long it took.
4. The chain keeps moving after a backup: the restore steps pause sending and reconcile before anything is sent.

## Monitoring and alerts

Today: containers restart by themselves and report health; `Settings/alerts.py` emails staff every 15 minutes from
two programs about stuck swaps, fills, Lightning payments and mints, jobs that stopped or fail, the node not ready,
late or failed backups, a stopped background worker, loans whose coins have no price, and a paused site.

1. Set `ALERT_EMAILS` to the people on call, and test it with `python manage.py check_alerts --dry-run`.
2. Add one check from outside the host, because nothing emails when the whole host is down: an uptime service that
   opens `/learn/` every few minutes and tells the owner when it fails.
3. Watch disk space on the host (the node, the database and the backups share it).
4. Keep the daily checks from the runbook, and write down who does them.

## Mainnet pilot

1. Pick the operators, by name, who may pause and resume.
2. Pick a value limit for the pilot and tell people it is a pilot. Nothing in the site enforces a limit yet: that is
   a design choice for the owner, best made together with the key custody decision.
3. Rehearse a pause: press "Pause sending" in Settings, try a send and a swap, see both refused and nothing in the
   mempool, then start sending again.
4. Meet the testnet release criteria for 30 days first.

## Decisions for the owner

- PostgreSQL, or SQLite on one host accepted in writing.
- Where the off-host backups go.
- Who gets the alerts and does the daily checks.
- The outside uptime check.
- The pilot's value limit and operators.
- Key custody: a separate signing service, or the risk accepted in writing (accepted on 2026-12-29 for Testnet).
