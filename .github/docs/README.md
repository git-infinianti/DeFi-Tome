# Internal Documentation

This directory contains maintainer-facing implementation references and
historical feature notes. Keep non-public Markdown documentation here rather
than adding standalone Markdown files at the repository root.

## Contents

### Operations and Security

- [Test site](TEST_SITE.md): run everything on one computer or server
- [Operator runbook](OPERATOR_RUNBOOK.md)
- [Testnet release criteria](TESTNET_RELEASE_CRITERIA.md)
- [Production plan](PRODUCTION_PLAN.md): secrets, database, backups, monitoring and the Mainnet pilot
- [Threat model](THREAT_MODEL.md)
- [Google and Discord sign-in](SOCIAL_SIGN_IN.md)
- [Two-step sign-in](TWO_STEP_SIGN_IN.md)
- [EVR for new accounts](NEW_ACCOUNT_EVR.md)

### Evrmore Assets

- [Asset integration summary](ASSET_INTEGRATION_SUMMARY.md)
- [Asset type reference](EVRMORE_ASSET_TYPES.md)
- [ASSET_METADATA_SPEC.md](ASSET_METADATA_SPEC.md): fields of the Evrmore asset metadata file, implemented in `Tome/Media/asset_metadata.py`
- [Asset integration security summary](SECURITY_SUMMARY.md) (historical, corrected)

### NFTs

- [NFT implementation checklist](NFT_IMPLEMENTATION_COMPLETE.md)
- [NFT frontend implementation summary](NFT_FRONTEND_IMPLEMENTATION.md)
- [NFT quick reference](NFT_QUICK_REFERENCE.md)

### Protocol Integrations

- [RIP-0010 address metadata tags](RIP-0010_ADDRESS_METADATA_TAGS.md)
- [External API, version 1](API.md): what it promises, and the Python client
- [Discord companion setup and API](DISCORD_COMPANION.md)
- [Selling for bitcoin over Lightning (EvrLight)](LIGHTNING.md)
- [Swaps on every copy of DeFi Tome](SHARED_SWAPS.md)
- [Quibloom, the pet game, and proof of game](QUIBLOOM.md)
- [Clubs, badges, members-only coins and creator earnings](CLUBS_AND_BADGES.md)
- [Quib Frontier, the trading town](FRONTIER.md)
- [Evrmore in the quib games: every kind of asset, keeper's marks, metadata](QUIB_ASSETS.md)
- [The money record: mints, burns and rule changes](MONEY.md)
- [The Counting House of Quib Frontier: pools, lending, savings and prices on the network](COUNTING_HOUSE.md)
- [Quib Exchange, companies around coins](EXCHANGE.md)
- [The casino: slot machines, cards and the daily wheel](CASINO.md)

### RPC Operations

- [Evrmore command cheatsheet](commands-cheatsheet.md)

The command cheatsheet is machine-validated by
`scripts/verify_rpc_cheatsheet.py`; keep its command-list format intact.

## Frontend Consistency

When adding a screen to an existing app, begin with the closest existing
template in that app and preserve its theme class, CSS variables, typography,
header/navigation structure, cards, and button states. Do not introduce a
one-off visual system for a feature unless the change is an intentional,
documented product-wide design decision. Check the new screen in both light and
dark themes before considering it complete.