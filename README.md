# StockDesk M6.2 — Supplier matching memory

Scanner-first inventory project. Current milestone: editable catalogue and stock receiving.

Requires Python 3.9+; no pip dependencies. From the repository directory, in Windows PowerShell 5.1 or 7:

```powershell
Copy-Item .env.example .env
notepad .env
# Save your JWT in EANDB_API_TOKEN, then:
python app.py
```

Open http://127.0.0.1:18787 and scan a barcode with Enter suffix. Hungarian titles preferred, then English, German, or another available language. The JWT is kept in the server process environment, not sent to the browser. Do not share it. No Icecat calls are made. The local SQLite file `stockdesk-cache.sqlite3` is created next to app.py; keep it when upgrading. Only successful product records are cached; repeat scans (including equivalent zero-padded GTINs) use the local cache. No automatic retry on upstream failure. The credit balance shown on cache hits is the last known balance, not a live account check. Product images and descriptions are omitted for now due to third-party rights; model/MPN is not guaranteed by this API. Stock receiving and reversals are supported; supplier CSV import and explicit pricing are supported. Do not expose this unauthenticated POC publicly. The cache prevents duplicate paid lookups within one running server instance; run only one instance per database.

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

- Create a manual product with 036000291452 (previous EAN-DB miss) and a Hungarian test name. Manual creation does not contact the API or add stock. M2 required a valid GTIN; M3 also supports manual products without a barcode.
- Note its SD-xxxxxx SKU. In lookup mode scan the EAN twice; stock stays at zero.
- In receiving mode submit it three times. Quantity becomes three. Scan its SKU once; quantity becomes four. Catalogue row clicks always look up, never receive.
- Undo one movement in the history. Quantity becomes three. Repeat the same undo via API; no second reversal. Restart; quantity and SKU persist.
- Each scan has a UUID; replaying the same event cannot add a second unit. Browser network failures show a retry button that reuses the event ID. Do not rescan an uncertain event without checking history.
- Existing products receive sequential SKUs automatically, and their starting quantity is zero. No opening inventory is imported. History is append-only, recent 100 movements shown; reversals don't delete history. Single server process only, local unauthenticated prototype. M2 did not support labels or aliases; see M3 below. No invoice cost lots or sales yet.

## M3.0

Product corrections (brand, model, MPN, Hungarian category) remain separate from provider data. Add aliases to an existing product; numeric GTINs are canonicalized, arbitrary supported ASCII identifiers are case-insensitive, and SD- is reserved. Manual products can have no external barcode; use their internal SKU. New receipts create exactly one pending label in the same transaction. Undo cancels only a pending associated label. Printed physical labels must be discarded manually if reversed. Existing movements are not backfilled. Manual label queueing and print confirmation never change stock. No direct printer integration yet; the preview uses Code 128 B and configurable browser print dimensions (default 50 x 30 mm). Confirm actual physical print before marking a job printed; cancelling the browser dialog leaves it pending. No automatic print confirmation. Long names may be truncated on small labels.

## Automated acceptance

`python -W default -m unittest -v` runs unit tests and HTTP integration tests (test_acceptance.py) in a temporary database; the provider is mocked, no real stock or credits are touched. `python test_acceptance.py` runs just the HTTP workflow. For optional real barcode entry use `python live_test.py` and enter EANs manually; the script automatically checks repeated cache hits, with a temporary database, but successful first lookups spend credits. Use 4710268250975, 5397184119709, 036000291452, 4710268250974. Physical printer and scanner acceptance remain manual.

## M4.0 supplier invoice and price preview

Import HUF supplier invoices using UTF-8 semicolon CSV with exact header `code;name;quantity;net_unit_huf;vat_percent`. Quantities are positive integer units; costs are net unit values, not line totals; decimal comma or point accepted. Use actual VAT percentage and supplier invoice data. No PDF/OCR, Billingo or supplier-specific import yet. Exact local barcode/SKU first, then unique explicitly stored MPN; manual links and rematching available. No paid lookup or stock movement on import, matching, or pricing. A repeated supplier+invoice number with same contents is idempotent; conflicting content is rejected. Invoice line price confirmation records net cost, VAT, markup and gross price in immutable history; one approved price per line. New approved price becomes current; verify before applying older invoices. Default preview 15% markup, 1 Ft upward rounding, configurable per confirmation. Markup is not gross margin. Pricing uses Decimal, not floats. No accounting-grade invoice totals or stock cost lot assignment yet. Sample: `examples/invoice.csv`. Run the full suite with `python -W default -m unittest -v`.

## M4.1 invoice-linked receiving

Import and review an invoice, then select it in the scanner panel and enter Bevételezés mode. Each scan receives exactly one unit, allocates to the first outstanding matched line in invoice position order (including when different lines have different costs), snapshots its net unit cost, VAT and any already approved gross price, and queues one label in the same transaction. New products can be matched automatically to previously unmatched lines by exact local code or unique stored MPN. Unmatched products and excess units are rejected, with no stock or label change; a new catalogue lookup may still consume one credit. Select general receiving explicitly to receive without an invoice. No retroactive allocation of existing movements. Undo restores the original line capacity and cancels pending labels; historical allocation remains, and relinking an allocated line is blocked even after undo. Price approval remains explicit, not automatically changed by receiving. No sales cost depletion or inventory valuation yet. Use a disposable DB for manual UI tests; the automated suite simulates all invoice and stock operations without live credits.

## M5.0 automatic pricing

Global policy defaults to disabled, 15% markup, 27% selling VAT, and 1 HUF upward rounding. Configure actual business rules before enabling. Product overrides can independently enable or disable automation, specify markup, selling VAT and rounding, or reset to global. Purchase VAT is retained separately; sales VAT is explicitly configurable. First successful invoice-linked receipt on an unpriced line approves its price in the same transaction when effective automation is enabled. Existing approved prices are never silently overwritten; older invoice dates cannot automatically replace prices from newer invoices. Manual approval is still available and can explicitly price older invoices; legacy approvals preserve original semantics. General receipts do not auto-price. Undo restores stock and invoice capacity but retains price approval/history. Same-day approvals follow receipt order. Changing a policy applies only to future unpriced lines; no retroactive revaluation. No automatic tax classification or landed-cost calculation. Run full suite; no live credits used.

## M6.0 NAV XML preview and Billingo probe

The official NAV 3.0 schema is at https://github.com/nav-gov-hu/Online-Invoice/tree/master/src/schemas/nav/gov/hu/OSA . Upload a UTF-8 InvoiceData XML via the invoice import preview; inspect customer/supplier, rows, skipped services and suggested supplier codes, enter verified matching codes and explicitly import the generated CSV. Current subset is normal HUF invoices, non-merged product rows with positive integer PIECE quantities and percentage VAT. Effective net unit cost is the line net amount divided by quantity, not pre-discount unitPrice. Reject modifications, special VAT, unsupported units, nonrepresentable unit cost and DTDs. No full schema validation; missing nature is warned. Service/other lines are excluded and not allocated to product costs. Supplier codes are not presumed globally unique; matching columns initially blank. The synthetic examples/nav-test.xml is a minimal parser fixture, not a valid complete NAV submission. No direct NAV API authentication yet. Check original invoice and recipient before import.

Billingo probe: use a V3 read-only API key if available; optionally set BILLINGO_API_KEY in private .env or enter it at the prompt. Run `python billingo_probe.py`, type YES. At most two GETs to /spendings and /spendings/{id}; prints field shapes only, no values or raw errors. Based on documented spending models, product lines are not confirmed; the probe does not import expenses, change Billingo or stock. No credentials in Git. Automated tests mock the probe; never make real requests.

## M6.1 Billingo incoming invoice import

Live capability probe confirmed items on GET /spendings/{id}. Set BILLINGO_API_KEY in private .env, restart, open Billingo bejövő számlák, search/paginate, preview one invoice, explicitly select inventory lines, optionally enter verified EAN/SKU, then import. No changes are made to Billingo. HUF only; supported whole-unit labels (db, darab, piece, pcs), positive net line amounts, numeric VAT strings or explicit percent; special VAT, negative/zero costs, fractional or unsupported units are excluded. Compare against original invoice before confirming; no reliable line-nature field or barcode was observed. Effective unit cost uses net_price/quantity and exact four-decimal representability. Import refetches preview and rejects changed fingerprint; organization+spending ID prevents duplicate imports, including conflicting selections. No automatic import, foreign currency conversion, credit-note processing, supplier mapping or outbound Billingo writes. Select all intended stock lines before confirming; adding omitted lines later requires a future correction workflow. Local unauthenticated prototype; keep loopback binding. Tests mock all external calls.

## M6.2 supplier matching memory

Billingo partner ID plus organization ID scope exact description associations (NFC and whitespace normalization only; case, punctuation and variants preserved). Preview shows prior confirmed SKU suggestions but never auto-selects stock lines. Explicitly opt into remembering a verified local SKU during import or line linking. Linking now supports scanning an unknown valid GTIN through the usual lookup/cache, then explicit product confirmation; lookup alone never receives. One paid lookup may be used for a new GTIN. Conflicting memories are rejected, not overwritten; forget an existing suggestion from the local invoice and confirm a new link. Forgetting does not change existing invoices. Missing stable partner identity disables learning; pre-M6.2 imported invoices retain all data but have no saved identity, so learning is available on newly imported invoices. Existing M6.1 fingerprints remain compatible. Import replay does not apply new memory opt-ins. No fuzzy matching, automatic stock selection or Billingo writes. Run all tests; live credentials are not required.

## M7.0 stock-out and FIFO

Eladás −1 mode records one local stock-out per scan (not a fiscal sale or receipt). It uses only local identifiers and never calls EAN-DB. Each sale consumes the oldest available receipt ID, preserving exact purchase cost and current approved selling price if known. General receipts have unknown purchase cost, never assumed zero. Unpriced removals are permitted and explicitly shown as unknown. Return restores the original receipt once; only use for sale reversal or resellable goods. No new label job on sale/return; original label jobs unchanged. Invoice delivery progress remains separate from sales. Undo receipt blocked while actively sold. Stock valuation shows known net purchase cost and separate unknown-cost unit count, not accounting-grade valuation. Sales and returns are append-only with an active allocation index. No cash register, Billingo sales, payment or fiscal integration. Existing receipt ledger remains intact; do not downgrade after recording sales. No external API requests in tests.

## M7.1 stocktaking and export

Per-product physical count preview and explicit adjustment with reason. Count confirmation uses an optimistic stock revision and event ID; stale preview is rejected, retries reuse the same event. Gains create unknown-cost units without labels, losses consume FIFO available units without recording a sale or changing invoice delivery progress; pending labels for lost units are cancelled. Count history remains permanent; corrections use a new physical count. Limit 1000 units discrepancy per confirmation. No simultaneous full-shop frozen stocktake yet; count one product at a time and pause physical movement while counting. CSV export includes all catalogue products including zero stock, known cost and unknown-cost quantity, approved selling price; UTF-8 BOM, semicolon delimiter and spreadsheet formula escaping. Operational data, not accounting-grade reporting. No external API calls for reconciliation or export.

## M7.2 opening stock and sales reports

Install `python -m pip install -r requirements.txt` (tzdata for Europe/Budapest reporting on Windows). Opening CSV header `code;quantity;net_unit_huf`: existing catalogue SKU/EAN only, integer quantity, optional net unit cost. Multiple distinct cost lots in CSV order; no previous stock or count history. Preview and explicit confirmation, 1000 lines/10000 units max, no labels, no EAN calls, no synthetic invoices. Replays protected; corrections through physical count. Migration of product master from old software remains separate. Reports use Budapest calendar dates, returns on actual return date, and historical price/cost snapshots; known amounts and comparable margin only, unknown events shown separately. No fiscal accounting claims. Sales CSV exports signed event direction with original positive unit amounts. No live credentials in tests.

## M8.0 security boundary

Default localhost development remains password-free. The server rejects unrecognized Host headers and cross-origin browser API requests. For optional localhost authentication run `python security.py`, copy the generated STOCKDESK_PASSWORD_HASH line into private .env, restart, and use http://127.0.0.1:18787 (or configured port). Never commit the hash or password. Single operator; 12-hour in-memory sessions, HttpOnly SameSite=Strict cookie, five failed login attempts per minute globally, logout and restart invalidate sessions. In authenticated mode API requests need X-StockDesk-Request: 1 and POST requires exact Origin. Browser UI supplies both. Health remains unauthenticated and contains only version/status. On expiry during a scan, open another tab to log in and retry the queued event in the original tab; reload loses the in-memory queue.

Network deployment requires STOCKDESK_PROXY_MODE=1, password hash and exact HTTPS STOCKDESK_PUBLIC_ORIGIN (no trailing slash), with the proxy preserving the public Host and Origin. TLS is NOT terminated by StockDesk. Backend must be private, inaccessible directly from clients; do not publish its port or expose plain HTTP. Secure cookies enabled in proxy mode. No forwarded-header trust. Localhost mode is a development convenience, not a production security boundary. Single operator, no per-user roles/audit attribution, no MFA, no persistent sessions. CSP permits existing inline script/style, a stricter CSP is deferred to UI redesign. Python's built-in HTTP server is still a prototype backend; do not expose to the public internet. Docker, proxy configuration and backups are separate milestones. Tests use synthetic secrets and direct loopback HTTP.

M8.0.1 hotfix: bounded POST body reads precede authentication decisions to avoid Windows TCP resets on rejected requests. JSON decoding and operation dispatch still require successful authentication/origin checks. Requests with invalid framing or excessive sizes are rejected without draining unbounded data; partial or timed-out uploads are closed. JSON responses carry explicit Content-Length.

## M8.1 Docker packaging

See [deployment guide](docs/DEPLOYMENT.md). Non-root container, private loopback port, named persistent volume, read-only production configuration and root filesystem, container health check, and Linux Docker CI smoke test for authentication and stock/label persistence across recreation. No real deployment or TLS/browser verification yet. Do not expose the backend directly. The container job uses only synthetic data and destroys only its own ephemeral CI volume.

## M8.2 verified backup/recovery

See [backup and recovery](docs/BACKUP.md) for online snapshots, integrity verification, offline restoration and daily cron example. Docker has a distinct backup volume. A cooperative database lock guards server startup and offline restore; external writers must also be stopped. No scheduler is installed automatically; no off-host copy, encryption or pruning yet. Tests include live WAL snapshot and restoration of stock and labels.

M8.2.1: Windows backup file flush requires a writable, non-truncating file descriptor. Keep fsync on both platforms; added tests for unchanged contents and no publication after a failed flush.
