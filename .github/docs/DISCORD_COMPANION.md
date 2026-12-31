# Discord Companion

Evrmore Bot is the Discord companion to DeFi Tome. People link their two
accounts with a one-time code, and the bot then reads from DeFi Tome through a
small API.

## Setup

The [test site](TEST_SITE.md) does this for you.

1. Create one shared key: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
2. In the DeFi Tome `.env`, set `COMPANION_BOT_KEY` to that key, and
   `COMPANION_BOT_INVITE_URL` to the bot's invite link if you want one shown.
3. Run `python manage.py migrate` and restart DeFi Tome.
4. In the bot's `.env`, set `DEFITOME_BOT_KEY` to the same key. In its
   `configuration.json`, set `defitome-url` to the address people use to open
   DeFi Tome. Restart the bot.

Serve DeFi Tome over HTTPS when the bot runs on another machine, because the
key is sent with every request. While `COMPANION_BOT_KEY` is empty the API
answers 503 and the page says the companion is not available.

## Linked roles

A server can give a role to people with a DeFi Tome account. The person opens the role in
Discord, comes to `/discord/role/`, signs in and agrees. The site then tells Discord whether
their email address is confirmed and when they opened the account, and keeps no access. The
facts are as old as that visit.

1. Set up [Discord sign-in](SOCIAL_SIGN_IN.md#discord) with the application the bot uses.
2. On that application's **General Information** page, fill in:
   - **Linked Roles Verification URL**: `<site address>/discord/role/`
   - **Terms of Service URL**: `<site address>/terms/`
   - **Privacy Policy URL**: `<site address>/privacy/`
   - **Interactions Endpoint URL**: leave it empty. The bot gets its commands another way, and
     an address here would stop them.
3. Restart the bot. It tells Discord what a role can ask for each time it starts.
4. In a server, open **Server Settings > Roles**, pick a role, then **Links**, and add the application.

`SITE_CONTACT` in `.env` is the address for questions shown on the terms and privacy pages. Those
pages describe what this code does, so change them when that changes.

## API

All paths are under `/api/v1/companion/` and need the `X-Companion-Key` header.
Read endpoints need `?network=testnet` or `?network=mainnet`.

| Method and path | Purpose |
|---|---|
| `POST link/` | Spend a code: `code`, `discord_user_id`, `discord_username` |
| `GET network/` | The network the site is on, and `can_send`: whether the operator allows sending there. Needs no `network` |
| `POST unlink/` | Remove a link: `discord_user_id` |
| `GET accounts/<discord_user_id>/` | Balance, assets, receive address, open trade counts |
| `GET offers/` | The 10 newest open swap offers, here and on other copies of DeFi Tome. `discord_user_id` adds those reserved for that person and, at the end, their own (`is_own`) |
| `GET markets/` | Active markets and last prices, then those that only other copies have |
| `GET bitcoin-offers/` | The 10 newest items for sale for bitcoin, here and in other apps: price in sats for each one, how many can be bought at a time, seller's username and note, and the page to pay on. Test bitcoin on `testnet`, real bitcoin on `mainnet` |
| `GET leaderboard/` | Arcade rankings (`casino`, `holdem` and the ended `dealer` game): top 10 names, wallet addresses and counts per list, for `casino` also the biggest win as a multiple of its bet; `period` is `week` (default), `last_week` or `all` |
| `GET announcements/` | News about what `discord_user_id` owns or follows |
| `GET announcements/deliveries/` | Up to 50 announcements still to be sent, each with the Discord ID to send it to |
| `POST announcements/delivered/` | Mark one as sent: `discord_user_id`, `announcement_id` |

Errors carry a stable `code`: `not_configured`, `bad_key`, `bad_network`,
`bad_request`, `invalid_code`, `already_linked`, `not_linked`. Links are returned
as paths, and the bot adds its configured `defitome-url`.

## Security

- Anyone holding the key can read every linked account's balances. Treat it as a
  secret and change it in both places if it leaks.
- Codes are stored hashed, work once, and expire after 10 minutes.
- Balances are the last ones DeFi Tome stored. The API never calls the node and
  never returns seeds, passphrases, or private keys.
- Only people who chose Follow on an item get its announcements as messages. Holding
  an item is not enough, because anyone can send an item to anyone.
- The weekly winners post in Discord names players by wallet address, never by username. The
  private `/leaderboard` reply and the site's own page show usernames.
- The leaderboard shows counts, never amounts. Players who hid themselves
  on the Leaderboard page, and inactive accounts, are left out.
- Sellers write the notes in `bitcoin-offers/` themselves, so the bot shows them as plain
  text. Paying happens on the item's page. The bot never pays or holds anything.
- The API has no way to spend, trade, or change settings.
