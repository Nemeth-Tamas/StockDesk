# StockDesk M0.2 — EAN-DB

Scanner-first inventory project. Current milestone: lookup-only proof of concept; no stock changes.

Requires Python 3.9+; no pip dependencies. From the repository directory, in Windows PowerShell 5.1 or 7:

```powershell
$secret = Read-Host 'EAN-DB JWT' -AsSecureString
$env:EANDB_API_TOKEN = [System.Net.NetworkCredential]::new('', $secret).Password
Remove-Variable secret
$env:STOCKDESK_PORT = '18787'
python app.py
```

Open http://127.0.0.1:18787 and scan a barcode with Enter suffix. Hungarian titles preferred, then English, German, or another available language. The JWT is kept in the server process environment, not sent to the browser. Do not share it. No Icecat calls are made. The local SQLite file `stockdesk-cache.sqlite3` is created next to app.py; keep it when upgrading. Only successful product records are cached; repeat scans (including equivalent zero-padded GTINs) use the local cache. No automatic retry on upstream failure. The credit balance shown on cache hits is the last known balance, not a live account check. Product images and descriptions are omitted for now due to third-party rights; model/MPN is not guaranteed by this API. No stock quantities, pricing, or intake changes. Do not expose this unauthenticated POC publicly. The cache prevents duplicate paid lookups within one running server instance; run only one instance per database.

Tests: `python -m unittest -v` (mocked network only).

See [requirements and roadmap](docs/ROADMAP.md).
