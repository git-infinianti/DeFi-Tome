# Two-Step Sign-In (2FA)

Anyone can turn this on under **Settings > Security**. Signing in then also needs
a 6-digit code from an authenticator app: Authy, Google Authenticator, 1Password
or any other that supports TOTP. There is nothing to configure; run
`python manage.py migrate` once.

## Staff must use it

Staff and superusers must use two-step sign-in (`STAFF_TWO_STEP_REQUIRED`, on by
default). A staff session that has not passed a code reaches only
`/user/two-step/staff/`, which either sets up an app or asks for a code, and
signing out. Everything else, the admin included, sends it there first; JSON
requests get a 403. This covers:

- **Staff without an app yet**: they sign in with their password as before, set
  up an app in about a minute, and carry on. Nobody is locked out.
- **Sessions opened before the rule**, or by the operator's `force_login`: they
  enter one code and carry on.

Staff cannot turn it off themselves. To move it to a new phone, the operator runs
`turn_off_two_step`, and the account sets it up again at its next visit. Set
`STAFF_TWO_STEP_REQUIRED=False` only on a copy where nobody else can reach the
admin.

## How it behaves

- **Every way in asks for the code**: password, linked Evrmore wallet, Google and
  Discord. The admin's own sign-in page cannot ask for it, so it sends these
  accounts to the main sign-in page.
- **Turning it on, turning it off and making new backup codes** ask for the
  password. Turning it on also needs a working code, so a failed scan cannot lock
  anyone out.
- **Backup codes**: ten, shown once, each usable once. Making new ones voids the old.
- **Wrong codes**: five lock the code step for 15 minutes. An app code cannot be
  used twice. Wrong codes also count toward the network address limit below.
- **Lost phone**: use a backup code, or turn it off from a browser that is still
  signed in. With neither, the operator runs
  `python manage.py turn_off_two_step <username>`.

## Sign-in limits

- **Per account**: five wrong passwords lock password sign-in to that account for
  15 minutes. Browsers that signed in to it before are counted apart.
- **Per network address**: `SIGN_IN_FAILURES_PER_ADDRESS` (20) failed sign-ins
  from one address, over all accounts and counting unknown usernames and wrong
  codes, stop password sign-in and codes from it for 15 minutes. This stops one
  common password being tried across many accounts. A browser that signed in to
  an account before skips it for that account, so a flood from a shared address
  never locks people out of their own browsers. The Cloudflare tunnel's
  `CF-Connecting-IP` header is trusted only from a loopback or private address,
  where the tunnel runs. The count lives in the cache, so each server process
  keeps its own; the site runs one.

## Limits

- It protects signing in. Browsers already signed in stay signed in, and sending
  coins asks for the password, not for a code.
- API keys and the Discord companion do not use it.
- The app's secret is encrypted with `WALLET_ENCRYPTION_KEYS`, and
  `rotate_wallet_encryption` covers it. Losing those keys loses it too.
- The server's clock must be right to within about 30 seconds.

New ways of signing in must end in `finish_sign_in` (`Tome/User/two_step.py`),
never in Django's `login()`. The pages are in `Tome/User/two_step_views.py`.
