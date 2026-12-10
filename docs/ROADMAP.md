# StockDesk — requirements and roadmap

## Core goal

Minimize time spent receiving stock. In receiving mode, every intentional scan adds one unit, without a separate intake form. Lookup-only mode must never change quantities.

## Permanent local catalogue

- Use local storage as the authoritative catalogue, not a temporary cache. Look up EAN-DB only when a validated barcode is not already known locally; save successful results permanently, including when quantity reaches zero.
- Normalize GTINs and keep internal SKUs and barcode aliases unique. Avoid duplicate paid requests during concurrent scans. No automatic retry of ambiguous upstream failures.
- Existing M0.2 SQLite data must survive migrations and upgrades. Provide local backup and restore, and support manual entry for unknown or incorrectly identified products.
- Separate product identity from stock movement history. Keep purchase batches and invoice references separate from the product master.
- Preserve manually corrected fields. External lookup must not overwrite approved names or models.
- Keep API tokens, live databases, invoices, and backups out of Git. Do not publish supplier or customer records.

## Hungarian names

- Final product names, labels, and invoice-facing names must support Hungarian. Preserve the provider title separately from the approved Hungarian display name.
- Prefer existing Hungarian names; if absent, generate a Hungarian suggestion using deterministic terminology or a separately configured translation provider.
- Preserve brands, model codes, technical specs and variants. Allow quick correction; persist approved translations and never repeatedly translate the same product.
- Hungarian category mappings and a Hungarian UI are proposed for the final version.

## Milestones

- M0.2: EAN-DB lookup, persistent SQLite cache, scanner queue, credit display. Live product retrieval demonstrated.
- M1.1: Local catalogue search and persistent Hungarian name overrides on the existing SQLite database; initial offline vocabulary suggestions and .env configuration. 14/14 regression tests passed on Windows.
- M2.0: Manual products with valid GTIN, persistent sequential SKUs, lookup by internal SKU, scan-driven receiving, append-only transaction history, reversal and event idempotency. Live scan demonstrated.
- M3.0: Product detail overrides, barcode-less products, barcode aliases, persistent label jobs, Code 128 browser print preview, manual print confirmation and automated HTTP acceptance. Pending labels cancel on undo. 25/25 tests passed on Windows; physical printing not verified.
- Future: richer Hungarian naming, direct printer integration and unattended printing after hardware configuration.
- M4.0: Structured supplier CSV import, exact local matching, manual linking, rematching, gross price preview, explicit approval and price history. 31/31 local tests passed; Windows and Ubuntu CI green after loopback HTTP fix.
- M4.1: Invoice-scoped receiving with immutable unit-cost allocation, per-line progress, over-receipt rejection, replay safety, undo and automatic label queue. 38/38 tests passed; Windows and Ubuntu CI green.
- M5.0: Global and per-product pricing policies, explicit selling VAT, automatic invoice-line approval on receipt, policy preview, audit metadata and safeguards. 46/46 local tests passed; Windows and Ubuntu CI green.
- Remaining M4/M5: Native supplier/Billingo invoice ingestion, price corrections and sales cost depletion/valuation.
- M6.0: Native NAV 3.0 InvoiceData XML preview (conservative HUF subset) and read-only Billingo spending capability probe; 56/56 local tests and both CI platforms passed. Live probe confirmed spending detail items.
- M6.1: Billingo incoming invoice search, preview, selected-line import, fingerprint and source-ID deduplication. 65/65 local tests and both CI platforms passed; live import verification pending.
- M6.2: Explicit supplier-scoped description memory, remembered SKU suggestions, scan-and-confirm invoice matching and forget action. 72/72 tests passed locally and CI green.
- Remaining M6: Correction workflow, optional direct NAV retrieval and Billingo exports.
- M7.0: Local scanner stock-out, FIFO unit allocation, immutable cost and selling price snapshots, resellable returns, known-cost inventory valuation. 80/80 local tests passed and CI green.
- M7.1: Per-product physical count, stale preview and idempotent audited reconciliation, FIFO losses, unknown-cost gains, full inventory CSV export. 88/88 tests and CI green.
- M7.2: Opening stock cost lots for existing catalogue, guarded atomic migration, date-filtered sales and returns reports with CSV. 96/96 local tests passed and CI green.
- Remaining M7: Full stocktake sessions, advanced reports and fiscal integration.
- M8.0: Single-operator password hash, expiring sessions, request origin and Host checks, private HTTPS proxy configuration guard. M8.0.1 Windows response fix: 106/106 local tests and both CI platforms green.
- M8.1: Non-root Docker packaging, private port, persistent volume and container CI smoke tests. All three CI jobs passed; real HTTPS deployment verification pending.
- M8.2: Verified online SQLite backup, offline restore and recovery CI; daily cron recipe. Linux and Docker passed; Windows failed six tests at read-only file fsync. M8.2.1 fixes the file handle mode and adds two regression tests; Windows, Ubuntu and Docker CI green (116 regression tests per OS).
- Remaining M8: Off-host backup configuration, migration from existing software and production acceptance.

## Revised delivery order (December 10, 2026)

1. M10 UI redesign and real-browser acceptance before any staging deployment.
2. Staging on echo1, including HTTPS, persistence and backup/recovery verification.
3. Controlled live scanner, invoice and inventory workflow acceptance.
4. M9 physical label printer integration after actual hardware confirmation.
5. Fix live-test findings, migrate product master and opening stock, parallel operation and production acceptance.

### M10 work in progress

- M10.1: Desktop-first Hungarian application shell, sidebar, dashboard backed by existing API responses, shared receiving/sales scanner workspace, dedicated catalogue/invoice/label/count/report/settings workspaces. Existing backend APIs and element IDs preserved. Leaving the scanner workspace resets the active mode to lookup without altering queued events; sale mode requires explicit confirmation. Browser smoke job covers authentication, navigation, cached lookup, receiving, sale, safe mode transitions, CSV and logout. CI acceptance pending.
- M10.2: Scanner-first receiving and sales UX; stable layout, queued/uncertain operations, safe retry, feedback and keyboard handling.
- M10.3: Catalogue, invoice and pricing workspace refinement.
- M10.4: Labels, counts, reports, settings and login styling.
- M10.5: Expanded browser acceptance including provider mocks, invoice matching and pricing, labels, stocktake, retry and session expiry.
- M10.6: Full regression and staging readiness.

No external lookup or translation credits should be spent by automated tests. No production deployment until M10 and browser acceptance are green.
