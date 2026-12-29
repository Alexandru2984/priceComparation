# PriceMatch product roadmap

PriceMatch is a private procurement and inventory application for an independent retailer. The public calculator provides an entry point for visitors while keeping operational prices, invoices, and inventory within the authorized workspace.

## Implemented product improvements

- Public unit-price and whole-package calculator with instant updates and a server-rendered fallback.
- Mobile navigation organized around documents, prices, inventory, and account settings.
- Purchase quote per tracked product, with whole-package quantities, volume prices, recent supplier offers, and transfer into a shopping list.
- Financial dashboard for 7, 30, 90, and 365 days, comparison coverage, actual purchase document filtering, and supplier price differences.
- Shopping list search, pagination, archiving, reopening, and duplication.
- Public page metadata, canonical URL, sitemap, robots directives, social preview, and installable application icons.
- Private requests and uploaded files have more restrictive handling. Spreadsheet and PDF processing have explicit resource limits.

## Next stages

| Priority | Feature | Acceptance criteria |
| --- | --- | --- |
| P0 | Current production release and MFA enrollment | Test administrator and operator access in staging; require MFA; verify package versions and an isolated restore before rollout. |
| P0 | Incident response and monitoring | Detect repeated denied logins, worker failure, stalled OCR jobs, irregular exports, and missing backups; send alerts to the service owner. |
| P1 | Document workflow robustness | Durable job leases and bounded retries; cancel queued requests; serialize document changes against active processing; provide retry reason and progress. |
| P1 | Purchase analysis and supplier scorecards | Compare historical as-of prices separately from current-reference savings; add supplier delivery, freshness, and price variance metrics; export filtered results. |
| P1 | Stock intelligence | Sales velocity, stock coverage days, expiry/lot tracking, restock recommendations using lead time and safety stock, and explicit unit conversions in POS imports. |
| P1 | Alerts and negotiation | Product watchlists, price-drop thresholds, configurable notifications, and exportable negotiation lists. |
| P1 | Mobile receiving and accessibility | Scan multiple products in sequence; show duplicate detection and receiving progress; cover keyboard navigation, screen readers, and common mobile browsers. |
| P2 | Import scaling | Move expensive catalog/price list/POS imports and exports to bounded background jobs with preview, progress, cancellation, and idempotent retry. |
| P2 | External onboarding | If public accounts are desired, design organizations, tenant ownership and memberships before opening registration; test isolation across every query, file, export, and background job. |
| P2 | Discoverability | Add practical guides for unit price, wholesale packs, VAT and retail margins, with separately indexable public pages and measured engagement. |
| P2 | Additional integrations | Evaluate authorized supplier feeds and POS connectors; preserve import compatibility and isolate credentials. |

### Release criteria

Each stage should preserve existing business data, use role checks at the server, include regression coverage, and pass the project checks in an isolated PostgreSQL environment. Production deployment follows staging verification, scoped recovery preparation and the existing infrastructure workflow.
