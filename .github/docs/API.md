# External API

The site answers programs under `/api/v1/`. The human guide is at `/api/docs/`, the exact description at
`/api/v1/openapi.json` (OpenAPI 3.1), and a Python client with no dependencies is in
[`sdk/python`](../../sdk/python/README.md).

## What version 1 promises

- Every path and method in `openapi.json` keeps working, with the same parameters and at least the same fields in
  its answers, for as long as the site serves version 1. New optional parameters and new answer fields may appear.
- Every answer under `/api/v1/` has the header `API-Version: 1`. The Python client refuses an answer with another
  major version.
- Errors always look like `{"success": false, "error": "..."}`, with the HTTP status saying what kind: 400 for a
  wrong parameter, 401 for a missing or wrong key, 403 for something not allowed, 429 for too many requests (with
  `Retry-After`), 500 when the node could not answer. What went wrong on the node stays in the site's log.
- Routes under `/api/v1/` that are not in `openapi.json` are kept for old links and only answer 403
  (`API/openapi.py`, `LOCKED`). They are not part of the promise.
- `info.version` in `openapi.json` and `api_version` in `/api/v1/info/` change their minor number when something is
  added, and their last number for fixes.

## Changing it

- Adding an optional parameter, an answer field or a new endpoint: describe it in `Tome/API/openapi.py` and raise
  the minor number of `VERSION` there and in `sdk/python`.
- Anything that could break a program that works today (removing or renaming a field or parameter, changing a type,
  a stricter limit on a parameter, a different status for the same case) goes into version 2 under `/api/v2/`.
  Version 1 keeps running beside it for at least 90 days after the change is announced on the site, and its answers
  then carry `Deprecation: true` and a `Sunset` date.
- `API/tests_openapi.py` fails when a route under `v1/` is neither described nor locked, when a described method is
  not served, or when an answer lacks a described field or has one that isn't described.

## Not in version 1

- The Discord companion's read-only API (`/api/v1/companion/`) has its own key and guide:
  [DISCORD_COMPANION.md](DISCORD_COMPANION.md).
- The explorer's JSON (`/explorer/api/`) is described at that address and may change with the explorer pages.
- The economy of a town of Quib Frontier, `GET /arcade/frontier/<town>/api/economy/`: the figures of its economy dashboard as JSON, for
  anybody, without a key. It only reads, answers with `Access-Control-Allow-Origin: *`, and counts against the same limit as the open
  API (`API_PUBLIC_REQUESTS_PER_MINUTE` a minute for each visitor, then 429 with `Retry-After`). A town that is not open here is 404.
  Amounts are text in the coin or good of the town (such as `"12.5"`), percentages are text, and times are town time in seconds
  (`day_length` is a day). The answer has `ok`, `version` (now 1; a field that changes meaning raises it), and:
  - `town`: number, title, network, status, and `wares` with the name and asset of the coin and the three goods.
  - `proof`: `deed` (the newest entry of the record that the figures stand on), `public_deed` and `digest` (the newest entry that the
    record shows, and its fingerprint), `held_back`, `town_time`, `rules_hash`, `pot`, links to the `record`, `record_file`, `page` and
    `api`, and the newest `statements` with their IPFS `cid` and `txid`. Replaying the record to `deed` gives the same figures.
  - `prices`: for each good `now`, `change_day`, `change_week`, `change_month` (percent), `low_month`, `high_month`, `last_day` (a price
    every `point_every` seconds, oldest first) and `days` (`day`, `number`: the day of the town from 1, `price` at its end, `trades`,
    `volume` in coins), at most 365. `specialty`: null, or what the town is rich in and short of.
  - `money`: `supply`, `chest`, `players`, their percent of the supply, `treasury`, `funds`, `insurance` (null in towns without them),
    `places` (every kind of owner and its coins), `granary` (saved, lent, rates, loans, fixed savings) and `days` (chest, players,
    treasury with its funds, insurance pool and idle savings at the end of each day).
  - `taxes`: null, or the rates now, the `round` that is on, `works`, and `rounds` (rates, `taxes` paid, `treasury_in`, `voters`,
    `split` as the votes decided, `spent` per line, `works` after it).
  - `land`: null, or plots, owned, owners, `median`, `low`, `high`, `tax_a_day`, `tax_week`, `taken`, `regions`.
  - `insurance`: null, or `rate`, `loss_ratio`, `pool`, `premiums`, `claims`, `paid`, `paid_of_premiums`, `recent` (the last 28 days),
    `policies`, `in_force`.
  - `activity`: players, `active_day`, `active_week`, trades, quibs by `jobs`, goods in the wild, with players and in the stalls, storms.

  No figure names a player or shows what one player holds. See [FRONTIER.md](FRONTIER.md#economy-dashboard).
- Nothing that sends coins, issues assets or signs. The site holds the keys, so those stay on its pages, behind
  sign-in and, for staff, two-step codes.
