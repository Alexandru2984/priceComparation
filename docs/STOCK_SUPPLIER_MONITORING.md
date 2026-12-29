# Advanced stock, supplier analysis, and operational monitoring

These workflows use the existing private store workspace and its authorized accounts.

## Stock management

Open **Gestiune → Stoc**, then select a product. The stock ledger remains the authoritative source of quantities. Configure the minimum and target quantity, supply lead time, and safety stock days in the stock policy. Existing policies receive zero days for the new settings, preserving the previous static replenishment policy.

- Record actual sales, receipts, wastage and adjustments using the stock movement form. Sales and wastage use negative quantities; receipts use positive quantities.
- Allocate a known lot from stock already recorded in the ledger. An allocation therefore does not increase total inventory. Enter the lot code, expiry date, and quantity in the product stock detail.
- Record an outgoing movement from the corresponding lot. The ledger and its remaining allocation decrease together. If a batch selection is required, the application refuses an outgoing movement that exceeds unallocated stock.
- Releasing an allocation returns the remaining quantity to unallocated stock and retains the allocation history. To write off expired stock, record an actual wastage movement against its lot.
- Physical inventory records the difference between the counted amount and current ledger as an audited adjustment. Resolve inconsistent batch allocations before shrinking the stock below assigned quantities.
- Existing receipt changes can expose a batch discrepancy; such items are flagged and excluded from automatic shopping recommendations until reconciled.

Coverage is calculated from recorded sales over 7, 30, or 90 days. Where sales exist and supply/safety days are configured, the reorder threshold is the greater of the configured minimum and average daily sales multiplied by lead time plus safety days. The target is at least the configured target and includes a replenishment interval. Expired allocated stock is omitted from estimated sellable stock. The generated list applies the selected period to all active products. Without recorded sales, the configured static thresholds remain applicable.

The administrative Excel export includes the current inventory, reorder policy, lot balances, and batch references on stock movements.

## Supplier analysis

Open **Prețuri → Analiză furnizori** or select a supplier from the supplier list. Choose 7, 30, 90, or 365 days, and optionally a supplier. The summary and spreadsheet include:

- Recorded purchase document totals and confirmed comparable line coverage.
- Product purchase quantities, landed cost, first and last observed date price, and weighted average cost.
- Current METRO reference impact and historical impact using the latest observed offer at or before each purchase date.
- Recent and stale supplier prices based on the configured supplier price age.

Purchase totals exclude price-list documents. Product trends use matched, confirmed lines with the same base unit and allocate document transport and discounts across all document lines. Historical reference offers are recorded observations rather than proof of availability on every date. A positive signed impact means an estimated additional cost. Missing reference observations remain visible through the comparison counts. Spreadsheet text is escaped by the existing formula-injection prevention mechanism.

## Monitoring

Open **Cont și sistem → Operare**. The administrator can run **Verifică acum** to collect current checks and open or resolve incidents. Scheduled checks persist incident state, first detection, latest observation, last attempted notification, successful notification, and resolution history.

The document worker periodically reports its heartbeat while idle and reports the active job when processing. The worker service templates limit Tesseract OpenMP threads to two; the existing per-attempt timeout is retained. The host-load check warns at a five-minute load average of twice the available logical processors and reports an error at four times the available processors. Monitoring also checks stalled/queued/failed document jobs, recent METRO failures and scheduled scan freshness, login attempts, denied requests, unusual export volume, disk capacity, sustained host load, lot discrepancies/expiry, data integrity, and MFA configuration.

A scheduled command is provided:

```bash
python manage.py monitor_pricematch
python manage.py monitor_pricematch --notify
python manage.py monitor_pricematch --fail-on-error
```

The notify option uses the existing Web Push configuration and subscribed administrator devices. Notifications contain a generic incident count and a link to the private operations page. They are deduplicated, retry failed deliveries after 15 minutes, and repeat persistent alerts at the configured interval. If no device is subscribed, incidents remain available in the operations page with notification status. The command can be run manually without sending notifications.

| Environment variable | Default | Purpose |
| --- | --- | --- |
| MONITOR_BACKUP_MAX_AGE_HOURS | 48 | Expected backup interval plus operating margin |
| MONITOR_BACKUP_SUCCESS_FILE | empty | Optional absolute path to the existing backup workflow's verified success marker |
| MONITOR_WORKER_IDLE_MINUTES | 3 | Maximum idle heartbeat age |
| MONITOR_JOB_STALE_MINUTES | 30 | Maximum active OCR job/heartbeat age |
| MONITOR_LOGIN_FAILURE_LIMIT | 10 | Warning threshold on recent active Axes failure counts |
| MONITOR_EXPORT_LIMIT | 10 | Warning threshold for export downloads in one hour |
| MONITOR_NOTIFICATION_REPEAT_HOURS | 24 | Reminder interval for unresolved incidents |

Without a configured success marker, the backup check uses freshness of the existing local portable backup manifest and its declared files. This is a freshness check; exercise isolated restore verification separately. For a weekly off-site backup cadence, configure the verified marker and an appropriate age limit after reviewing the deployed backup workflow. Keep the marker readable by the dedicated PriceMatch runtime account.

Deployment templates `deploy/vps/pricematch-monitor.service` and `deploy/vps/pricematch-monitor.timer` run checks every five minutes. Install them only as part of the approved PriceMatch release, using the existing service identity, application directory, Python environment, and environment file. Apply migrations 0033 and 0034 before activating the updated application and worker. Validate the timer through its journal, a fresh heartbeat, a successful manual check, and a test push on an authorized device.

If the database itself is unavailable, the monitoring command fails and the system service reports the failure. In-app incident persistence and Web Push delivery depend on database availability. Existing host-level monitoring should cover service/process and database outages. Old resolved incidents follow the existing activity log retention period; unresolved incidents remain visible.
