# DeFi Tome Python client

A client for version 1 of the [DeFi Tome API](../../.github/docs/API.md), with nothing to install but Python 3.10
or newer. It covers the stable endpoints that `/api/v1/openapi.json` describes.

    pip install ./sdk/python

```python
from defitome import Client, RateLimited

tome = Client('https://tome.example.com')
print(tome.info()['blockchain']['blocks'])
for page in tome.iter_assets('GOLD*'):
    print(page)

keyed = Client('https://tome.example.com', api_key='...')
print(keyed.execute('getblockcount'))
```

- Every method returns the JSON the site answered, without the `success` field.
- An error raises `ApiError` with `status` and the site's `error` text. `RateLimited` (HTTP 429) carries
  `retry_after` in seconds; reads are retried after that wait up to `retries` times (2 by default).
- `execute` is never retried, because a node command may have run even when the answer was lost.
- The client checks that the site speaks version 1 (the `API-Version` header) and raises `VersionMismatch`
  otherwise.

Run its tests from the repository: `python Tome/manage.py test API.tests_sdk`.
