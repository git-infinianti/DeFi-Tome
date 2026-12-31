# Creator announcements

The person who controls an asset can post updates about it. People see them on
the asset's page, under **More > Updates**, and as Discord messages if they
follow the asset and have linked Discord (see `DISCORD_COMPANION.md`).

## How it works

- Evrmore has a built-in message channel for every asset with an owner token. A
  transfer of `GOLD!` from an address back to itself, carrying an IPFS hash, is a
  message about `GOLD`. Only the holder of `GOLD!` can make one.
- A separate channel asset is optional, so creators do not pay the 100 EVR that a
  `GOLD~NEWS` channel would cost. They pay the normal network fee.
- A creator can make a news channel such as `GOLD~NEWS` and send it to someone who posts
  for them. That person can speak for `GOLD` but can't make more of it. The page names
  the channel.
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

- News posted on other copies of DeFi Tome is read from the chain by the background
  worker, about every ten minutes for each asset that someone here holds or follows,
  going back 30 days at first. The file has to be available on IPFS.
- Messages of other Evrmore wallets show up only if their file has the form above.
- Discord messages stop for announcements older than 7 days, so nobody gets a
  pile of old news after the bot was off.
