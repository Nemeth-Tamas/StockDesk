# StockDesk M2.0 — Scanner-first receiving

Scanner-first inventory project. Current milestone: editable catalogue and stock receiving.

Requires Python 3.9+; no pip dependencies. From the repository directory, in Windows PowerShell 5.1 or 7:

```powershell
Copy-Item .env.example .env
notepad .env
# Save your JWT in EANDB_API_TOKEN, then:
python app.py
```

Open http://127.0.0.1:18787 and scan a barcode with Enter suffix. Hungarian titles preferred, then English, German, or another available language. The JWT is kept in the server process environment, not sent to the browser. Do not share it. No Icecat calls are made. The local SQLite file `stockdesk-cache.sqlite3` is created next to app.py; keep it when upgrading. Only successful product records are cached; repeat scans (including equivalent zero-padded GTINs) use the local cache. No automatic retry on upstream failure. The credit balance shown on cache hits is the last known balance, not a live account check. Product images and descriptions are omitted for now due to third-party rights; model/MPN is not guaranteed by this API. Stock receiving and reversals are supported; pricing and invoicing are not. Do not expose this unauthenticated POC publicly. The cache prevents duplicate paid lookups within one running server instance; run only one instance per database.

Tests: `python -m unittest -v` (mocked network only).

See [requirements and roadmap](docs/ROADMAP.md).

Configuration is read from `.env` beside `app.py` at startup. Existing process environment variables override the file. `.env` is ignored by Git; keep it private. Do not overwrite an existing `.env` when upgrading.

M1.1 adds local catalogue search and separately persisted Hungarian name overrides. Existing SQLite rows are retained. The suggestion engine uses a limited offline IT vocabulary; suggestions may be incomplete and need approval. Existing records may lack language metadata. No extra EAN-DB call is made for translation or editing. M2.0 introduces explicit receiving mode.

## Home test barcodes

- `4710268250975`: previously retrieved Genius mouse; cache hit expected only on a database already containing it.
- `04710268250975`: equivalent GTIN-14; must resolve to the same entry.
- `5397184119709`: Dell G5 5587, known from Icecat; EAN-DB coverage unverified.
- `036000291452`: valid UPC-A; EAN-DB coverage unverified.
- `4710268250974`: invalid check digit; no API call.

Use a temporary database for live experiments that should not enter the real catalogue; use mocked unit tests for zero-credit verification.

## M2.0 acceptance test

Use a separate test database. Set STOCKDESK_DB=stockdesk-test.sqlite3 in .env or set the process environment variable before starting the server. Existing environment variables override .env. Do not mix test and real stock movements.

- Create a manual product with 036000291452 (previous EAN-DB miss) and a Hungarian test name. Manual creation does not contact the API or add stock. Current manual entry requires a valid GTIN; products without a barcode are planned separately.
- Note its SD-xxxxxx SKU. In lookup mode scan the EAN twice; stock stays at zero.
- In receiving mode submit it three times. Quantity becomes three. Scan its SKU once; quantity becomes four. Catalogue row clicks always look up, never receive.
- Undo one movement in the history. Quantity becomes three. Repeat the same undo via API; no second reversal. Restart; quantity and SKU persist.
- Each scan has a UUID; replaying the same event cannot add a second unit. Browser network failures show a retry button that reuses the event ID. Do not rescan an uncertain event without checking history.
- Existing products receive sequential SKUs automatically, and their starting quantity is zero. No opening inventory is imported. History is append-only, recent 100 movements shown; reversals don't delete history. Single server process only, local unauthenticated prototype. No invoice cost lots, label printing, arbitrary barcode aliases or sales yet.
