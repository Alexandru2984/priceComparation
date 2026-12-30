from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.conf import settings
from django.db.models import Max, Prefetch
from django.utils import timezone
from openpyxl import Workbook

from comparator.models import Invoice, InvoiceLine, MetroOffer, Product, SupplierOffer

from .exports import _append_streaming_sheet

ZERO = Decimal("0")


def supplier_analysis(start_date, end_date, supplier=None):
    """Analyze verified purchases and recorded reference offers for a bounded period."""
    invoices = Invoice.objects.filter(issued_at__range=(start_date, end_date)).exclude(
        document_type=Invoice.DocumentType.PRICE_LIST
    ).select_related("supplier").prefetch_related(
        Prefetch("lines", queryset=InvoiceLine.objects.select_related("matched_product"))
    )
    if supplier:
        invoices = invoices.filter(supplier=supplier)
    invoices = list(invoices)
    product_ids = {
        line.matched_product_id
        for invoice in invoices
        for line in invoice.lines.all()
        if line.matched_product_id and not line.needs_review
    }
    today = timezone.localdate()
    references = defaultdict(list)
    for offer in MetroOffer.objects.filter(product_id__in=product_ids, valid_from__lte=today).prefetch_related(
        "volume_tiers"
    ):
        references[offer.product_id].append(offer)

    rows = {}
    products = {}
    for invoice in invoices:
        row = rows.setdefault(invoice.supplier_id, {
            "supplier": invoice.supplier, "document_count": 0, "purchase_total": ZERO,
            "line_count": 0, "verified_count": 0, "current_count": 0, "historical_count": 0,
            "current_impact": ZERO, "historical_impact": ZERO, "latest_purchase": invoice.issued_at,
            "fresh_products": 0, "stale_products": 0, "product_ids": set(),
        })
        lines = list(invoice.lines.all())
        invoice._prefetched_merchandise_total_gross = sum((line.merchandise_total_gross for line in lines), ZERO)
        row["document_count"] += 1
        row["purchase_total"] += invoice.calculated_document_total_gross
        row["line_count"] += len(lines)
        row["latest_purchase"] = max(row["latest_purchase"], invoice.issued_at)

        for line in lines:
            if line.needs_review or not line.matched_product_id or line.base_unit != line.matched_product.base_unit:
                continue
            line.invoice = invoice
            row["verified_count"] += 1
            row["product_ids"].add(line.matched_product_id)
            key = (invoice.supplier_id, line.matched_product_id)
            product_row = products.setdefault(key, {
                "supplier": invoice.supplier, "product": line.matched_product,
                "quantity": ZERO, "spend": ZERO, "dates": {}, "current_count": 0,
                "historical_count": 0, "current_impact": ZERO, "historical_impact": ZERO,
            })
            quantity = line.total_base_quantity
            cost = line.landed_total_gross
            product_row["quantity"] += quantity
            product_row["spend"] += cost
            daily = product_row["dates"].setdefault(invoice.issued_at, [ZERO, ZERO])
            daily[0] += quantity
            daily[1] += cost

            offers = references[line.matched_product_id]
            current = Product.select_metro_offer([offer for offer in offers if offer.active], quantity)
            historical = Product.select_metro_offer(
                [offer for offer in offers if offer.valid_from <= invoice.issued_at], quantity
            )
            for kind, offer in (("current", current), ("historical", historical)):
                if not offer:
                    continue
                comparison = line.comparison(offer)
                if comparison:
                    for target in (row, product_row):
                        target[f"{kind}_count"] += 1
                        target[f"{kind}_impact"] += comparison["total_impact"]

    cutoff = today - timedelta(days=settings.SUPPLIER_PRICE_MAX_AGE_DAYS)
    freshness = (
        SupplierOffer.objects.filter(supplier_id__in=rows, valid_from__lte=today)
        .values("supplier_id", "product_id").annotate(latest=Max("valid_from"))
    )
    for observation in freshness:
        row = rows[observation["supplier_id"]]
        row["fresh_products" if observation["latest"] >= cutoff else "stale_products"] += 1

    supplier_rows = sorted(rows.values(), key=lambda row: (-row["purchase_total"], row["supplier"].name))
    total = sum((row["purchase_total"] for row in supplier_rows), ZERO)
    for row in supplier_rows:
        row["product_count"] = len(row.pop("product_ids"))
        row["coverage"] = Decimal(row["verified_count"]) * 100 / row["line_count"] if row["line_count"] else ZERO
        row["share"] = row["purchase_total"] * 100 / total if total else ZERO

    product_rows = []
    for row in products.values():
        dated = sorted(row.pop("dates").items())
        first_date, (first_quantity, first_cost) = dated[0]
        last_date, (last_quantity, last_cost) = dated[-1]
        first_price = first_cost / first_quantity
        last_price = last_cost / last_quantity
        row.update({
            "first_date": first_date, "last_date": last_date,
            "first_price": first_price, "last_price": last_price,
            "average_price": row["spend"] / row["quantity"],
            "change_percent": (last_price - first_price) * 100 / first_price
            if len(dated) > 1 and first_price else None,
            "observations": len(dated),
        })
        product_rows.append(row)
    product_rows.sort(key=lambda row: (-row["spend"], row["product"].name, row["supplier"].name))
    return {
        "start_date": start_date, "end_date": end_date, "supplier": supplier,
        "rows": supplier_rows, "products": product_rows, "purchase_total": total,
        "document_count": sum(row["document_count"] for row in supplier_rows),
        "current_impact": sum((row["current_impact"] for row in supplier_rows), ZERO),
        "historical_impact": sum((row["historical_impact"] for row in supplier_rows), ZERO),
        "current_count": sum(row["current_count"] for row in supplier_rows),
        "historical_count": sum(row["historical_count"] for row in supplier_rows),
    }


def supplier_analysis_xlsx(report):
    workbook = Workbook(write_only=True)
    _append_streaming_sheet(workbook, "Furnizori", [
        "Furnizor", "Documente", "Achiziții (lei)", "Linii verificate", "Linii totale",
        "Produse", "Linii comparate actual", "Impact actual (lei)", "Linii comparate istoric",
        "Impact istoric (lei)", "Ultima achiziție", "Prețuri recente", "Prețuri vechi",
    ], (
        (row["supplier"].name, row["document_count"], row["purchase_total"], row["verified_count"],
         row["line_count"], row["product_count"], row["current_count"], row["current_impact"],
         row["historical_count"], row["historical_impact"], row["latest_purchase"],
         row["fresh_products"], row["stale_products"])
        for row in report["rows"]
    ))
    _append_streaming_sheet(workbook, "Produse", [
        "Furnizor", "Produs", "UM", "Cantitate", "Achiziții (lei)", "Prima dată", "Prima valoare",
        "Ultima dată", "Ultima valoare", "Preț mediu", "Schimbare (%)",
        "Impact actual (lei)", "Impact istoric (lei)",
    ], (
        (row["supplier"].name, row["product"].name, row["product"].base_unit, row["quantity"], row["spend"],
         row["first_date"], row["first_price"], row["last_date"], row["last_price"], row["average_price"],
         row["change_percent"], row["current_impact"], row["historical_impact"])
        for row in report["products"]
    ))
    content = BytesIO()
    workbook.save(content)
    return content.getvalue()
