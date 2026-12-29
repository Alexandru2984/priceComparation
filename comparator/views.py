from datetime import timedelta
from decimal import Decimal

from django.shortcuts import render
from django.utils import timezone

from .models import (
    AutomationRun,
    InventoryItem,
    Invoice,
    InvoiceLine,
    MetroOffer,
    MetroPriceAnomaly,
    OperationalIncident,
    PriceAlert,
    Product,
    Supplier,
)
from .services.insights import (
    catalog_quality_summary,
    current_metro_offers_prefetch,
    matching_quality_summary,
    purchase_comparisons,
    recent_metro_changes,
)


def dashboard(request):
    recent_invoices = Invoice.objects.select_related("supplier")[:6]
    review_count = InvoiceLine.objects.filter(needs_review=True).count()
    periods = (7, 30, 90, 365)
    period = next((days for days in periods if request.GET.get("days") == str(days)), 30)
    end_date = timezone.localdate()
    start_date = end_date - timedelta(days=period - 1)
    comparisons, total_lines = purchase_comparisons(start_date, end_date)
    comparisons.sort(key=lambda item: abs(item[1]["total_impact"]), reverse=True)
    extra_cost = sum((result["total_impact"] for _, result in comparisons if result["total_impact"] > 0), Decimal("0"))
    savings = sum((-result["total_impact"] for _, result in comparisons if result["total_impact"] < 0), Decimal("0"))
    suppliers = {}
    for line, result in comparisons:
        row = suppliers.setdefault(line.invoice.supplier_id, {
            "name": line.invoice.supplier.name, "lines": 0, "net_impact": Decimal("0"),
            "extra_cost": Decimal("0"),
        })
        row["lines"] += 1
        row["net_impact"] += result["total_impact"]
        row["extra_cost"] += max(result["total_impact"], Decimal("0"))
    supplier_rows = sorted(suppliers.values(), key=lambda row: row["extra_cost"], reverse=True)[:5]
    alerts = [
        alert
        for alert in PriceAlert.objects.select_related("product")
        .prefetch_related(current_metro_offers_prefetch("product__metro_offers"))
        .filter(active=True)
        if alert.is_triggered
    ]
    supplier_count = Supplier.objects.count()
    document_count = Invoice.objects.count()
    inventory_count = InventoryItem.objects.filter(active=True).count()
    return render(
        request,
        "comparator/dashboard.html",
        {
            "recent_invoices": recent_invoices,
            "review_count": review_count,
            "product_count": Product.objects.filter(active=True).count(),
            "offer_count": MetroOffer.objects.filter(active=True).count(),
            "comparisons": comparisons[:8],
            "total_impact": extra_cost - savings,
            "extra_cost": extra_cost,
            "savings": savings,
            "comparison_count": len(comparisons),
            "total_lines": total_lines,
            "comparison_coverage": len(comparisons) * 100 / total_lines if total_lines else 0,
            "supplier_rows": supplier_rows,
            "operational_incidents": OperationalIncident.objects.filter(resolved_at__isnull=True).count() if request.user.is_superuser else 0,
            "periods": periods,
            "period": period,
            "start_date": start_date,
            "end_date": end_date,
            "triggered_alert_count": len(alerts),
            "triggered_alerts": alerts[:6],
            "metro_changes": recent_metro_changes(),
            "quality": catalog_quality_summary(),
            "matching_quality": matching_quality_summary(),
            "open_metro_anomalies": MetroPriceAnomaly.objects.filter(status=MetroPriceAnomaly.Status.OPEN).count(),
            "recent_automation": AutomationRun.objects.select_related("metro_job")[:5],
            "supplier_count": supplier_count,
            "document_count": document_count,
            "inventory_count": inventory_count,
        },
    )
