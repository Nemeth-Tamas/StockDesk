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
- M1.1: Local catalogue search and persistent Hungarian name overrides on the existing SQLite database; initial offline vocabulary suggestions and .env configuration. Await local acceptance testing.
- M1.2–M1.3: Improve Hungarian naming, add manual products and barcode aliases. Verify offline lookup after restart.
- M2: Scan-driven receiving, internal SKU generation, transaction history, undo/reversal, safeguards against duplicate delivery of a scan event. Distinct lookup/receiving modes.
- M3: Label printing, configurable label template, retry failed prints without doubling stock.
- M4: Invoice import, matching supplier lines to product identities, quantities and cost batches; review uncertain matches.
- M5: Configurable VAT, markup and rounding rules; preserve price history.
- M6: Billingo integration, subject to API capabilities and permissions; prevent duplicate exports.
- M7: Sales, returns, adjustments, reconciliation and exports.
- M8: Migration from existing inventory software, deployment, access control, backups, restore test.

M1–M8 are proposed implementation milestones, not completed features. No external lookup or translation credits should be spent by automated tests.
