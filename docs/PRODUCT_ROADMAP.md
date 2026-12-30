# PriceMatch product roadmap

PriceMatch is the private procurement and inventory application for one independent store. It uses the existing authorized accounts, catalog, purchase documents, and stock ledger. The public calculator provides an independent price comparison tool.

## Implemented product improvements

- Public unit-price and whole-package calculator, mobile navigation, accessible controls, and installable application assets.
- Purchase quote per tracked product, with whole-package quantities, volume prices, recent supplier offers, and transfer into a shopping list.
- Financial dashboard for 7, 30, 90, and 365 days, comparison coverage, actual purchase document filtering, and supplier price differences.
- Shopping list search, pagination, archiving, reopening, and duplication.
- Supplier analysis for selected periods and suppliers, with weighted product price evolution, observed purchase costs, current and historical METRO references, price freshness, and Excel export.
- Advanced stock management with physical counts, tracked lot quantities, expiry alerts, coverage days, configurable lead time and safety stock, and consumption-based replenishment.
- Supplier purchase orders generated from shopping lists, whole-package quantity and price snapshots, manual send confirmation, dated invoice-linked partial receipts, over-delivery checks, and Excel order download.
- Document-file fingerprints, duplicate confirmation, cancellation of queued work, bounded transient OCR retries, stale-worker recovery and serialized document modifications.
- Mobile stocktake sessions with barcode/manual product lookup, signed count snapshots, lot-aware ledger reconciliation, admin application and count history.
- Profitability scenarios with independent acquisition and retail VAT, waste, margin targets, estimated period results and break-even units.
- Monthly commercial analytics with document spend, comparable-product category cost trends, supplier delivery performance and spreadsheet export.
- Daily work board with actionable document, order, stock, price, margin and operations priorities; replenishment accounts for outstanding sent orders.
- Operational heartbeat for the OCR worker, incident recording and resolution history, queue/access/backup/disk checks, periodic monitoring, and deduplicated administrator Web Push notifications.
- Public page metadata, canonical URL, sitemap, robots directives, social preview, and private index exclusion.
- Restricted request and file handling, resource bounds, and verified backup restoration.

## Remaining release and improvement stages

| Priority | Feature | Acceptance criteria |
| --- | --- | --- |
| P0 | Current production release and MFA enrollment | Test administrator access and recovery in staging, validate dependencies and migrations 0033–0037, require MFA, and verify an isolated restore before rollout. |
| P0 | Activate operational monitoring | Enable the dedicated timer using the actual runtime identity, verify the OCR heartbeat and backup cadence, and exercise an administrator notification. |
| P1 | Document workflow adoption | Run the legacy document fingerprint index after migration, review duplicates and reconcile document totals against the originals. |
| P1 | Stock management | Review physical counts and batch allocations regularly. Extend batch workflow using real receiving and expiry data from the store as needed. |
| P1 | Supplier analysis adoption | Record actual order-send and receipt dates, then review observed delivery performance and cost variance. |
| P1 | Operational reliability | Verify backup restorations, measure incident detection and recovery time, and exercise the offline incident response procedure. |

Each stage preserves existing business data, uses server-side authorization, includes regression coverage, and passes the project checks in an isolated PostgreSQL environment. Production deployment follows staging verification, scoped recovery preparation and the existing infrastructure workflow.

See [stock, supplier analysis and monitoring](STOCK_SUPPLIER_MONITORING.md) for the current workflows.

See [store workflows](STORE_WORKFLOWS.md) for purchase orders, document processing, stocktakes, scenarios, commercial analytics, and the daily work board.
