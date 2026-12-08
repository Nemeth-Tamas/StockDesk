# StockDesk M1.1 — Local catalogue

Scanner-first inventory project. Current milestone: editable local catalogue; no stock changes.

Requires Python 3.9+; no pip dependencies. From the repository directory, in Windows PowerShell 5.1 or 7:

```powershell
Copy-Item .env.example .env
notepad .env
# Save your JWT in EANDB_API_TOKEN, then:
python app.py
```

Open http://127.0.0.1:18787 and scan a barcode with Enter suffix. Hungarian titles preferred, then English, German, or another available language. The JWT is kept in the server process environment, not sent to the browser. Do not share it. No Icecat calls are made. The local SQLite file `stockdesk-cache.sqlite3` is created next to app.py; keep it when upgrading. Only successful product records are cached; repeat scans (including equivalent zero-padded GTINs) use the local cache. No automatic retry on upstream failure. The credit balance shown on cache hits is the last known balance, not a live account check. Product images and descriptions are omitted for now due to third-party rights; model/MPN is not guaranteed by this API. No stock quantities, pricing, or intake changes. Do not expose this unauthenticated POC publicly. The cache prevents duplicate paid lookups within one running server instance; run only one instance per database.

Tests: `python -m unittest -v` (mocked network only).

See [requirements and roadmap](docs/ROADMAP.md).

Configuration is read from `.env` beside `app.py` at startup. Existing process environment variables override the file. `.env` is ignored by Git; keep it private. Do not overwrite an existing `.env` when upgrading.

M1.1 adds local catalogue search and separately persisted Hungarian name overrides. Existing SQLite rows are retained. The suggestion engine uses a limited offline IT vocabulary; suggestions may be incomplete and need approval. Existing records may lack language metadata. No extra EAN-DB call is made for translation or editing. No stock movement is implemented yet.

## Home test barcodes

- `4710268250975`: previously retrieved Genius mouse; cache hit expected only on a database already containing it.
- `04710268250975`: equivalent GTIN-14; must resolve to the same entry.
- `5397184119709`: Dell G5 5587, known from Icecat; EAN-DB coverage unverified.
- `036000291452`: valid UPC-A; EAN-DB coverage unverified.
- `4710268250974`: invalid check digit; no API call.

Use a temporary database for live experiments that should not enter the real catalogue; use mocked unit tests for zero-credit verification.
