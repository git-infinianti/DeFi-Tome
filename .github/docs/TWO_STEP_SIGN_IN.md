# Two-Step Sign-In (2FA)

Anyone can turn this on under **Settings > Security**. Signing in then also needs
a 6-digit code from an authenticator app: Authy, Google Authenticator, 1Password
or any other that supports TOTP. There is nothing to configure; run
`python manage.py migrate` once.

## How it behaves

- **Every way in asks for the code**: password, linked Evrmore wallet, Google and
  Discord. The admin's own sign-in page cannot ask for it, so it sends these
  accounts to the main sign-in page.
- **Turning it on, turning it off and making new backup codes** ask for the
  password. Turning it on also needs a working code, so a failed scan cannot lock
  anyone out.
- **Backup codes**: ten, shown once, each usable once. Making new ones voids the old.
- **Wrong codes**: five lock the code step for 15 minutes. An app code cannot be
  used twice.
- **Lost phone**: use a backup code, or turn it off from a browser that is still
  signed in. With neither, the operator runs
  `python manage.py turn_off_two_step <username>`.

## Limits

- It protects signing in. Browsers already signed in stay signed in, and sending
  coins asks for the password, not for a code.
- API keys and the Discord companion do not use it.
- The app's secret is encrypted with `WALLET_ENCRYPTION_KEYS`, and
  `rotate_wallet_encryption` covers it. Losing those keys loses it too.
- The server's clock must be right to within about 30 seconds.

New ways of signing in must end in `finish_sign_in` (`Tome/User/two_step.py`),
never in Django's `login()`. The pages are in `Tome/User/two_step_views.py`.
