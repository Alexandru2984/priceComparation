# PriceMatch product roadmap

PriceMatch is the private procurement and inventory application for one independent store. It uses the existing authorized accounts, catalog, purchase documents, and stock ledger. The public calculator provides an independent price comparison tool.

## Implemented product improvements

- Public unit-price and whole-package calculator, mobile navigation, accessible controls, and installable application assets.
- Purchase quote per tracked product, with whole-package quantities, volume prices, recent supplier offers, and transfer into a shopping list.
- Financial dashboard for 7, 30, 90, and 365 days, comparison coverage, actual purchase document filtering, and supplier price differences.
- Shopping list search, pagination, archiving, reopening, and duplication.
- Supplier analysis for selected periods and suppliers, with weighted product price evolution, observed purchase costs, current and historical METRO references, price freshness, and Excel export.
- Advanced stock management with physical counts, tracked lot quantities, expiry alerts, coverage days, configurable lead time and safety stock, and consumption-based replenishment.
- Operational heartbeat for the OCR worker, incident recording and resolution history, queue/access/backup/disk checks, periodic monitoring, and deduplicated administrator Web Push notifications.
- Public page metadata, canonical URL, sitemap, robots directives, social preview, and private index exclusion.
- Restricted request and file handling, resource bounds, and verified backup restoration.

## Remaining release and improvement stages

| Priority | Feature | Acceptance criteria |
| --- | --- | --- |
| P0 | Current production release and MFA enrollment | Test administrator access and recovery in staging, validate dependencies and the two additive migrations, require MFA, and verify an isolated restore before rollout. |
| P0 | Activate operational monitoring | Enable the dedicated timer using the actual runtime identity, verify the OCR heartbeat and backup cadence, and exercise an administrator notification. |
| P1 | Document workflow robustness | Durable job leases and bounded retries, cancellation of queued requests, serialized document changes while processing, and precise progress/retry reasons. |
| P1 | Stock management | Review physical counts and batch allocations regularly. Extend batch workflow using real receiving and expiry data from the store as needed. |
| P1 | Supplier analysis | Measure delivery performance once actual order and receipt dates are recorded. Review cost variance and negotiation opportunities using the existing report. |
| P1 | Operational reliability | Verify backup restorations, measure incident detection and recovery time, and exercise the offline incident response procedure. |

Each stage preserves existing business data, uses server-side authorization, includes regression coverage, and passes the project checks in an isolated PostgreSQL environment. Production deployment follows staging verification, scoped recovery preparation and the existing infrastructure workflow.

See [stock, supplier analysis and monitoring](STOCK_SUPPLIER_MONITORING.md) for the current workflows.
