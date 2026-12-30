# Store workflows

PriceMatch remains a single-store application using its existing private accounts, authorization rules, purchase documents and stock ledger. The following workflows are available from the private navigation.

## Supplier orders and receipts

1. Open a shopping list and choose **Create order**. Select the supplier, remaining products and optional expected delivery date.
2. PriceMatch snapshots the requested base quantities and available supplier prices, rounding to whole packs where an applicable source offer exists. An unknown price remains blank. Previously ordered quantities from the same list are subtracted.
3. Download the order workbook if needed. Mark the order sent after placing it with the supplier.
4. Record the supplier invoice or receipt, activate stock receipt and confirm the lines. Open the order and associate that document with its real receipt date.
5. The order derives fulfilled quantities from existing invoice-linked stock movements. Link additional documents for partial deliveries. Over-delivery and unordered products are displayed separately. A document can belong to only one order, and linking it cannot create another stock movement.

Invoice corrections are reflected in order progress. Removing an association does not alter stock. A draft or sent order can be canceled before any receipts are linked. Expected delivery dates and the actual receipt dates power the commercial delivery report.

Replenishment subtracts outstanding base quantities from sent orders and excludes unresolved lot-allocation conflicts. Drafts are not counted as incoming inventory.

## Document processing

New uploads receive SHA-256 content fingerprints. Concurrent PostgreSQL uploads of identical bytes are serialized. Uploads matching another document require explicit confirmation; repeated pages and other matching documents are shown on the document detail page. The supplier, document number and issue-date uniqueness rule remains active.

After applying migration 0036, index existing files from the same authorized application environment:

```bash
python manage.py index_document_files
```

The command reads file contents without changing them, stores only fingerprints and reports missing, unreadable or oversized files. It is safe to rerun. An unreadable file remains unindexed. Duplicate detection works on identical file bytes; edited photographs or scans of the same invoice still need identity and manual review.

Queued processing can be canceled before a worker claims it. The prior document status and processing message are restored. Temporary OCR failures receive up to three attempts with increasing delays. Permanent failures require operator review or an explicit reprocessing request. Reprocessing existing lines continues to require replacement confirmation and creates a revision. The worker serializes invoice changes and rejects outdated claims; periodic recovery requeues abandoned work without reclaiming a transaction that still holds its document lock. Failed processing preserves the earlier committed lines.

The document list can filter reconciliation differences greater than 0.05 lei. Select calculated OCR alternatives directly in bulk review, then verify quantities, packaging, discounts, SGR, transport and the printed total before confirming lines. Confirmation requires compatible base units and an associated product for non-METRO documents.

## Mobile physical stocktake

Create an inventory session and scan a barcode or search by product name. Camera scanning uses the browser's local BarcodeDetector and requires camera permission on a supported secure browser. Manual EAN entry and product search remain available.

Record the whole-product physical count in its catalog base unit. A signed snapshot ties the count to the stock quantity at form load. If the ledger changes, reopen the count and recount the product. Counts remain editable or removable until the session closes.

An administrator applies the session atomically. Only counted products are adjusted; uncounted products are unchanged. The application rejects obsolete counts and counts below allocated lot quantities. Reconcile lot allocations before applying such a count. An applied count retains its original quantity, the physical count, difference and any resulting ledger movement.

## Profitability scenarios

Open the simulator from the margin report or choose a product from inventory. Current cost and pricing inputs can be loaded into a scenario, or a manual scenario can use a supplied acquisition cost. Adjust purchase VAT, retail VAT, sold-unit size, waste, target margin, fixed costs for the selected period and expected sold units.

The calculation removes VAT from both acquisition cost and retail price and spreads expected waste over sellable units. Contribution per sold unit is net retail price minus effective net cost. A positive contribution allows a break-even quantity of fixed costs divided by contribution, rounded up to whole sold units. The simulator rounds the target retail price upward to cents and never modifies inventory pricing policy. The period result is an estimate before income tax.

## Commercial report

Choose 3, 6 or 12 calendar months, optionally scoped to a supplier. The current month is partial. Document spending uses the entered printed gross total where present and the calculated total otherwise; documents lacking both are counted separately. Price lists are excluded. The report flags differences between declared and calculated totals.

Category merchandise costs exclude SGR and include allocated transport and document discounts. The monthly price change compares products observed in both months, using the previous month's normalized quantities and each month's weighted effective unit cost. Products without a comparable observation do not enter the index.

Delivery performance is based on orders sent within the selected period and actual linked receipt dates. It includes completed and partial orders, overdue orders, fulfilled article counts, average time to full receipt and on-time delivery among completed orders with recorded deadlines. Different physical units are not summed into a supplier fulfilment percentage.

The workbook contains monthly spend, category trends, supplier spend and delivery performance. The administrator's complete data export also includes order headers, lines, receipt associations, stocktake sessions and physical counts.

## Daily work board

The board groups active work by urgency and links directly to the affected records:

- OCR errors, active processing and documents requiring review or total reconciliation.
- Unsent, overdue and outstanding supplier orders.
- Expired and soon-to-expire stock, lot-allocation conflicts and uncovered replenishment quantities.
- Negative contribution margins, price thresholds and potential differences between current supplier offers.
- Open stocktakes and system incidents.

The counts represent actionable conditions, so a product may appear in more than one group. Status is derived from the underlying business records. The price difference between whole-package offers is an estimate before transportation; the shopping-list optimizer handles supplier-level transport and order minimums.

## Release verification

Apply migrations 0035–0037 through the normal staging and release workflow, after backing up the scoped production database and verifying restoration. Confirm the legacy fingerprint indexing command, test a partial receipt, review a stocktake adjustment and verify the commercial workbook. Keep required CI security and test checks enabled.
