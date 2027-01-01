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
- Nothing that sends coins, issues assets or signs. The site holds the keys, so those stay on its pages, behind
  sign-in and, for staff, two-step codes.
