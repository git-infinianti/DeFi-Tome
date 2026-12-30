# Google and Discord Sign-In

People can create an account, or sign in, with Google or Discord. Each button
appears once its id and secret are both set. Creating them is free.

The return address is `<site address>/user/social/<google or discord>/callback/`.
It must match exactly, including `http` or `https`, the port and the last slash.
For local work, register both of these per provider if you open the site both ways:

- `http://127.0.0.1:8000/user/social/google/callback/`
- `http://localhost:8000/user/social/google/callback/`

## Google

1. Open the [Google Auth Platform](https://console.cloud.google.com/auth/overview),
   create or pick a project, and fill in the app name and support email. Choose
   **External** as the audience.
2. Under **Clients**, create a client of type **Web application** and add the
   return address under **Authorized redirect URIs**.
3. Copy the client ID and secret into `GOOGLE_OAUTH_CLIENT_ID` and
   `GOOGLE_OAUTH_CLIENT_SECRET` in `.env`.
4. Before real users arrive, open **Audience** and select **Publish app**. The app
   only asks for the email address, which is a basic scope.

## Discord

1. Open the [Discord Developer Portal](https://discord.com/developers/applications).
   The application that Evrmore Bot already uses works here too.
2. On its **OAuth2** page, add the return address under **Redirects** and save.
3. Copy the client ID and client secret into `DISCORD_OAUTH_CLIENT_ID` and
   `DISCORD_OAUTH_CLIENT_SECRET` in `.env`. The secret is not the bot token.

Then run `python manage.py migrate` and restart the app. Behind an HTTPS proxy,
also set `DJANGO_TRUST_PROXY_SSL_HEADER=True`, or the return address starts with
`http` and the provider refuses it.

## How it behaves

- **New people** choose a username and a password after the provider confirms their
  email. The password protects the wallet: it is asked for before spending or
  showing the recovery phrase. It also lets them in if they lose the Google or
  Discord account.
- **An existing account with the same email** is never joined automatically,
  because its address may not have been verified. Its owner signs in with the
  password and connects Google or Discord in Settings.
- **Connecting and removing** a provider asks for the password.
- Accounts are matched on the provider's permanent id, never on email or username.
- Google and Discord tokens are used once and not stored.
- The same Discord keys and return address serve [roles for people with an account](DISCORD_COMPANION.md#linked-roles).
- Signing in with Discord does not link the [companion bot](DISCORD_COMPANION.md),
  which has its own one-time code.

The code is in `Tome/User/social_auth.py` (the exchange with the provider) and
`Tome/User/social_views.py` (the pages).
