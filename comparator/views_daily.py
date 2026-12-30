from collections import defaultdict
from decimal import Decimal

from django.db.models import Count
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_safe

from .models import (
    DocumentProcessingJob,
    InventoryItem,
    Invoice,
    OperationalIncident,
    PriceAlert,
    PurchaseOrder,
    StocktakeSession,
)
from .services.insights import (
    current_metro_offers_prefetch,
    current_source_options,
    profitability_analysis,
    source_option_prefetches,
)
from .services.inventory import inventory_intelligence, inventory_with_balance
from .services.invoices import unreconciled_invoices
from .services.purchases import delivery_progress

PREVIEW_LIMIT = 6


def _url(name, *args):
    return reverse(f"comparator:{name}", args=args)


def _entry(label, detail, href):
    return {"label": label, "detail": detail, "href": href}


def _group(title, severity, rows, href, count=None):
    rows = list(rows)
    return {
        "title": title, "severity": severity, "entries": rows[:PREVIEW_LIMIT],
        "count": len(rows) if count is None else count, "href": href,
    }


def _invoice_group(title, severity, invoices, href, detail=None):
    return _group(title, severity, (
        _entry(str(invoice), detail(invoice) if detail else invoice.issued_at.strftime("%d.%m.%Y"),
               _url("invoice_detail", invoice.pk))
        for invoice in invoices.select_related("supplier")[:PREVIEW_LIMIT]
    ), href, invoices.count())


def _inventory_entry(row, detail):
    return _entry(row["item"].product.name, detail, _url("inventory_item_detail", row["item"].pk))


def _quantity(quantity, row):
    return f"{quantity.normalize():f} {row['item'].product.base_unit}"


@require_safe
def daily_board(request):
    today = timezone.localdate()
    groups = []
    incidents = OperationalIncident.objects.filter(resolved_at__isnull=True).order_by("severity", "-opened_at")
    operations_url = _url("operations") if request.user.is_superuser else _url("readiness")
    groups.append(_group("Incidente de sistem", "urgent", (
        _entry(incident.title, incident.get_severity_display(), operations_url)
        for incident in incidents[:PREVIEW_LIMIT]
    ), operations_url, incidents.count()))

    invoices = Invoice.objects.all()
    groups.append(_invoice_group("Documente cu eroare OCR", "urgent", invoices.filter(status=Invoice.Status.ERROR),
                                 _url("invoice_list") + "?status=ERROR"))
    groups.append(_invoice_group("Totaluri de reconciliat", "urgent", unreconciled_invoices(invoices),
                                 _url("invoice_list") + "?reconciliation=unbalanced",
                                 lambda invoice: f"Diferență {invoice.total_difference:.2f} lei"))
    groups.append(_invoice_group("Documente de verificat", "work", invoices.filter(status=Invoice.Status.REVIEW),
                                 _url("invoice_list") + "?status=REVIEW"))
    pending = DocumentProcessingJob.objects.filter(status__in=["PENDING", "RUNNING"]).select_related("invoice__supplier")
    groups.append(_group("Procesare OCR activă", "info", (
        _entry(str(job.invoice), job.get_status_display(), _url("invoice_detail", job.invoice_id))
        for job in pending[:PREVIEW_LIMIT]
    ), _url("document_inbox"), pending.count()))

    deliveries = delivery_progress(PurchaseOrder.objects.filter(canceled=False).select_related("supplier"))
    incoming = defaultdict(Decimal)
    overdue, outstanding, drafts = [], [], []
    for delivery in deliveries:
        order = delivery["order"]
        detail = f"{delivery['fulfilled_lines']}/{delivery['ordered_lines']} produse complete"
        if order.expected_on:
            detail += f" · termen {order.expected_on:%d.%m.%Y}"
        entry = _entry(str(order), detail, _url("purchase_order_detail", order.pk))
        if not order.sent_at:
            drafts.append(entry)
        elif not delivery["completed_on"]:
            for product_id, quantity in delivery["outstanding_quantities"].items():
                incoming[product_id] += quantity
            (overdue if delivery["overdue"] else outstanding).append(entry)
    orders_url = _url("purchase_order_index")
    groups.extend([
        _group("Comenzi întârziate", "urgent", overdue, orders_url + "?status=overdue"),
        _group("Comenzi în așteptarea recepției", "work", outstanding, orders_url + "?status=incoming"),
        _group("Comenzi în ciornă", "work", drafts, orders_url + "?status=draft"),
    ])

    inventory = inventory_intelligence(inventory_with_balance(
        InventoryItem.objects.filter(active=True).prefetch_related(*source_option_prefetches("product__"))
    ))
    conflicts, expired, expiring, reorder, replenishing, opportunities, losses = [], [], [], [], [], [], []
    for row in inventory:
        item = row["item"]
        if row["allocation_conflict"]:
            conflicts.append(_inventory_entry(row, "Stocul și cantitățile din loturi nu coincid."))
        if row["expired"]:
            expired.append(_inventory_entry(row, f"{_quantity(row['expired'], row)} expirate"))
        if row["expiring"]:
            expiring.append(_inventory_entry(row, f"{_quantity(row['expiring'], row)} expiră în 7 zile"))
        if row["required"] > 0 and not row["allocation_conflict"]:
            expected = incoming[item.product_id]
            uncovered = max(row["required"] - expected, Decimal("0"))
            if uncovered:
                detail = f"Necesar neacoperit: {_quantity(uncovered, row)}"
                if expected:
                    detail += f" · în comandă: {_quantity(expected, row)}"
                reorder.append(_inventory_entry(row, detail))
                options = current_source_options(item.product, uncovered)
                if len(options) > 1:
                    best, worst = options[0], options[-1]
                    difference = worst["total"] - best["total"]
                    if difference > 0:
                        opportunities.append((difference, _entry(
                            item.product.name, f"{difference:.2f} lei diferență între oferte · {best['source']}",
                            _url("product_detail", item.product_id) + f"?quantity={uncovered:f}",
                        )))
            else:
                replenishing.append(_inventory_entry(row, f"{_quantity(expected, row)} deja în comandă"))
        analysis = profitability_analysis(item)
        if analysis["status"] == "LOSS":
            losses.append(_entry(
                item.product.name, f"{analysis['margin_amount_net']:.2f} lei contribuție netă / vânzare",
                _url("profitability_simulator") + f"?item={item.pk}",
            ))
    stock_url = _url("inventory_index")
    groups.extend([
        _group("Loturi de reconciliat", "urgent", conflicts, stock_url + "?status=conflict"),
        _group("Produse expirate", "urgent", expired, stock_url + "?status=expiry"),
        _group("Produse cu marjă negativă", "urgent", losses, _url("margin_analysis")),
        _group("Expirări în următoarele 7 zile", "work", expiring, stock_url + "?status=expiry"),
        _group("De reaprovizionat", "work", reorder, stock_url + "?status=reorder"),
        _group("Necesar acoperit de comenzi trimise", "info", replenishing, orders_url + "?status=incoming"),
        _group("Diferențe de preț favorabile", "work",
               [entry for _, entry in sorted(opportunities, key=lambda row: row[0], reverse=True)], stock_url + "?status=reorder"),
    ])

    alerts = PriceAlert.objects.filter(active=True).select_related("product").prefetch_related(
        current_metro_offers_prefetch("product__metro_offers")
    )
    groups.append(_group("Alerte de preț atinse", "work", (
        _entry(alert.product.name, f"Prag {alert.target_price:.2f} lei / {alert.product.base_unit}",
               _url("product_detail", alert.product_id))
        for alert in alerts if alert.is_triggered
    ), _url("price_alert_list")))
    stocktakes = StocktakeSession.objects.filter(status=StocktakeSession.Status.OPEN).annotate(line_count=Count("lines"))
    groups.append(_group("Inventare în curs", "work", (
        _entry(session.name, f"{session.line_count} produse numărate", _url("stocktake_detail", session.pk))
        for session in stocktakes[:PREVIEW_LIMIT]
    ), _url("stocktake_index"), stocktakes.count()))
    groups = sorted((group for group in groups if group["count"]), key=lambda group: {"urgent": 0, "work": 1, "info": 2}[group["severity"]])
    return render(request, "comparator/daily_board.html", {
        "today": today, "groups": groups,
        "urgent_count": sum(group["count"] for group in groups if group["severity"] == "urgent"),
        "work_count": sum(group["count"] for group in groups if group["severity"] == "work"),
        "info_count": sum(group["count"] for group in groups if group["severity"] == "info"),
    })
