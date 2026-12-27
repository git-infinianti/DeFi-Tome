# Creator announcements

The person who controls an asset can post updates about it. People see them on
the asset's page, under **More > Updates**, and as Discord messages if they
follow the asset and have linked Discord (see `DISCORD_COMPANION.md`).

## How it works

- Evrmore has a built-in message channel for every asset with an owner token. A
  transfer of `GOLD!` from an address back to itself, carrying an IPFS hash, is a
  message about `GOLD`. Only the holder of `GOLD!` can make one.
- No separate channel asset is needed, so creators do not pay the 100 EVR that a
  `GOLD~NEWS` channel would cost. They pay the normal network fee.
- `GOLD#1`, `$GOLD` and `GOLD~X` show the announcements of `GOLD`. `GOLD/COIN` has
  an owner token of its own and shows its own.
- The IPFS file is JSON with `schema` (`defitome.announcement`), `version`,
  `network`, `asset`, `title`, `message`, `created_at` and an optional `link`. It
  never contains the name of the account that posted it.

## Running it

- Run `python manage.py migrate`.
- Posting needs an IPFS node (`IPFS_STORAGE_API_URL`) and an RPC endpoint that may
  sign, the same as sending funds.
- Staff can hide an announcement from the site and Discord in the Django admin.
  Nothing can remove it from the blockchain.

## Limits

- Only announcements posted through this DeFi Tome site are shown. Messages sent
  with other Evrmore wallets are not read from the chain.
- Discord messages stop for announcements older than 7 days, so nobody gets a
  pile of old news after the bot was off.
