# EVR for new accounts

Every new account gets a little EVR to start with, 10 by default, out of a pool that admins fill. Testnet and Mainnet
each have a pool, an on/off setting and terms of their own. Testnet starts on, Mainnet starts off. The code is in `Tome/Welcome`.

## For admins

Open **More > EVR for new accounts** (`/settings/new-accounts/`). It shows the pool of the network that the site is on.

- **Fill the pool** from your own wallet, or send EVR to the address shown there from anywhere. Any staff account can.
- **Settings**, for superusers: on or off, the amount, and the most gifts in 24 hours (100 on Testnet and 10 on Mainnet to begin with).
- **Take it back**, for superusers: moves what is in the pool to your wallet. You pay that network fee.

When the pool is too low for those who wait, staff see a note on their home page.

## Who gets it

An account made while the gift is on gets in line, on the network that the site is on at that moment. So a Testnet account
never gets real EVR later, and accounts from before this feature get nothing. It is paid by itself:

1. once it has a wallet and a confirmed email address, right after the step that completes this,
2. in the order in which people signed up, and up to 25 in one transaction,
3. for those left waiting, as soon as an admin fills the pool on this page, or by the job `pay_welcome_gifts` every 5 minutes.

The pool pays the network fee, because a new account has nothing to pay it with. While the gift is off, or the site is on the
other network, nobody is paid and those in line keep their place.

## Against many accounts of one person

- One gift for a mailbox. `some.one+2@googlemail.com` and `someone@gmail.com` are the same one.
- At most 3 gifts in 30 days for one email domain, with its subdomains, unless it is a large public one (`PUBLIC_DOMAINS`).
- An end to the gifts of 24 hours.

These also hold after an account is deleted. For that, only keyed hashes of the mailbox and domain are kept, made with
`DJANGO_SECRET_KEY`: after a change of that key, old mailboxes are not recognized any more. Someone with many real email
addresses can still get several gifts, so on Mainnet keep only as much in the pool as you are ready to give away.

## Taking it out again

- The smallest amount of EVR that can be sent from any wallet here is 10 (`SMALLEST_WITHDRAWAL` in `Wallet/views.py`). It holds for
  everyone, on both networks, and also between people here. Other coins and items have no minimum. Because of the network
  fee, 10 EVR can only leave a wallet that has a little more.
- An account that got in line can see its recovery words once 1 EVR from outside has arrived, in one payment or several
  (`Welcome/recovery_words.py`). Outside means that this site has no key for any address that paid. So the gift, and EVR from other
  accounts, offers or prizes here, don't count. For a Mainnet gift only real EVR counts. Once open, the words stay open.
  Staff, and accounts that never got in line, are not locked.

Until the words are open, their owner has no copy of the wallet: if this site is lost, so is the wallet. The page says so.

## Test

    cd Tome && python manage.py test Welcome
    python scripts/e2e_practice.py --evrmored /path/to/evrmored --only welcome
