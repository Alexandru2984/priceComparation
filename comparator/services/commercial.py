from collections import defaultdict
from datetime import date
from decimal import Decimal
from io import BytesIO

from django.db.models import Prefetch
from django.utils import timezone
from openpyxl import Workbook

from comparator.models import Invoice, InvoiceLine, PurchaseOrder

from .exports import _append_streaming_sheet
from .purchases import delivery_progress

ZERO = Decimal("0")


def shift_month(day, delta):
    year, month = divmod(day.year * 12 + day.month - 1 + delta, 12)
    return date(year, month + 1, 1)


def _supplier_delivery_rows(start, end, supplier):
    orders = PurchaseOrder.objects.filter(sent_at__date__range=(start, end)).select_related("supplier")
    if supplier:
        orders = orders.filter(supplier=supplier)
    rows = {}
    for delivery in delivery_progress(orders, through=end):
        order = delivery["order"]
        row = rows.setdefault(order.supplier_id, {
            "supplier": order.supplier, "sent": 0, "canceled": 0, "completed": 0,
            "partial": 0, "overdue": 0, "ordered_lines": 0, "fulfilled_lines": 0,
            "on_time": 0, "dated_completed": 0, "lead_days": 0,
        })
        row["sent"] += 1
        if order.canceled:
            row["canceled"] += 1
            continue
        row["ordered_lines"] += delivery["ordered_lines"]
        row["fulfilled_lines"] += delivery["fulfilled_lines"]
        if delivery["completed_on"]:
            row["completed"] += 1
            row["lead_days"] += (delivery["completed_on"] - timezone.localtime(order.sent_at).date()).days
            if order.expected_on:
                row["dated_completed"] += 1
                row["on_time"] += int(delivery["completed_on"] <= order.expected_on)
        elif delivery["first_receipt"]:
            row["partial"] += 1
        row["overdue"] += int(delivery["overdue"])
    for row in rows.values():
        row["average_lead_days"] = Decimal(row["lead_days"]) / row["completed"] if row["completed"] else None
        row["fulfilment_percent"] = Decimal(row["fulfilled_lines"]) * 100 / row["ordered_lines"] if row["ordered_lines"] else None
        row["on_time_percent"] = Decimal(row["on_time"]) * 100 / row["dated_completed"] if row["dated_completed"] else None
    return sorted(rows.values(), key=lambda row: (-row["sent"], row["supplier"].name))


def commercial_report(month_count, supplier=None, end=None):
    today = end or timezone.localdate()
    current_month = today.replace(day=1)
    months = [shift_month(current_month, offset) for offset in range(1 - month_count, 1)]
    monthly = {month: {
        "month": month, "spend": ZERO, "documents": 0, "declared": 0, "missing": 0, "unreconciled": 0,
    } for month in months}
    categories = defaultdict(Decimal)
    supplier_spend = defaultdict(Decimal)
    product_prices = defaultdict(dict)
    invoices = Invoice.objects.filter(issued_at__range=(months[0], today)).exclude(
        document_type=Invoice.DocumentType.PRICE_LIST
    ).select_related("supplier").prefetch_related(Prefetch("lines", queryset=InvoiceLine.objects.select_related("matched_product")))
    if supplier:
        invoices = invoices.filter(supplier=supplier)
    for invoice in invoices.iterator(chunk_size=100):
        month = invoice.issued_at.replace(day=1)
        row = monthly[month]
        lines = list(invoice.lines.all())
        invoice._prefetched_merchandise_total_gross = sum((line.merchandise_total_gross for line in lines), ZERO)
        row["documents"] += 1
        if invoice.document_total_gross is not None:
            amount = invoice.document_total_gross
            row["declared"] += 1
            row["unreconciled"] += int(not invoice.is_reconciled)
        elif lines:
            amount = invoice.calculated_document_total_gross
        else:
            amount = ZERO
            row["missing"] += 1
        row["spend"] += amount
        supplier_spend[(month, invoice.supplier_id, invoice.supplier.name)] += amount
        for line in lines:
            line.invoice = invoice
            verified = not line.needs_review and line.matched_product_id and line.base_unit == line.matched_product.base_unit
            category = (line.matched_product.get_category_display() or "Fără categorie") if verified else "De verificat / neasociat"
            cost = line.landed_total_gross
            categories[(month, category)] += cost
            if verified and line.total_base_quantity > 0:
                observation = product_prices[(month, category)].setdefault(line.matched_product_id, [ZERO, ZERO])
                observation[0] += line.total_base_quantity
                observation[1] += cost

    category_rows = []
    for (month, category), spend in sorted(categories.items()):
        previous = product_prices.get((shift_month(month, -1), category), {})
        current = product_prices.get((month, category), {})
        # Price the previous month's physical basket at both months' observed
        # unit costs. Products absent in either month do not enter the index.
        comparable = previous.keys() & current.keys()
        previous_cost = sum((previous[pk][1] for pk in comparable), ZERO)
        current_cost = sum((previous[pk][0] * current[pk][1] / current[pk][0] for pk in comparable), ZERO)
        category_rows.append({
            "month": month, "category": category, "spend": spend, "comparable": len(comparable),
            "cost_change_percent": (current_cost - previous_cost) * 100 / previous_cost if previous_cost else None,
        })
    return {
        "start": months[0], "end": today, "monthly": list(monthly.values()),
        "total": sum((row["spend"] for row in monthly.values()), ZERO),
        "document_count": sum(row["documents"] for row in monthly.values()),
        "missing_count": sum(row["missing"] for row in monthly.values()),
        "unreconciled_count": sum(row["unreconciled"] for row in monthly.values()),
        "max_monthly": max((row["spend"] for row in monthly.values()), default=ZERO) or Decimal("1"),
        "categories": category_rows,
        "supplier_spend": [
            {"month": month, "supplier": name, "spend": spend}
            for (month, _, name), spend in sorted(supplier_spend.items())
        ],
        "deliveries": _supplier_delivery_rows(months[0], today, supplier),
    }


def commercial_xlsx(report):
    workbook = Workbook(write_only=True)
    _append_streaming_sheet(workbook, "Luni", [
        "Luna", "Achiziții cu TVA", "Documente", "Total tipărit", "Fără valoare", "Total nealiniat",
    ], ((row["month"], row["spend"], row["documents"], row["declared"], row["missing"], row["unreconciled"])
        for row in report["monthly"]))
    _append_streaming_sheet(workbook, "Categorii", [
        "Luna", "Categorie", "Cost marfă cu TVA", "Produse comparabile", "Variația costului coșului %",
    ], ((row["month"], row["category"], row["spend"], row["comparable"], row["cost_change_percent"])
        for row in report["categories"]))
    _append_streaming_sheet(workbook, "Achiziții furnizori", ["Luna", "Furnizor", "Achiziții cu TVA"],
                            ((row["month"], row["supplier"], row["spend"]) for row in report["supplier_spend"]))
    _append_streaming_sheet(workbook, "Livrări furnizori", [
        "Furnizor", "Comenzi trimise", "Anulate", "Complete", "Parțiale", "Întârziate",
        "Articole comandate", "Articole complete", "Articole complete %", "Zile medii până la completare",
        "Livrări complete cu termen", "La timp %",
    ], ((row["supplier"].name, row["sent"], row["canceled"], row["completed"], row["partial"],
         row["overdue"], row["ordered_lines"], row["fulfilled_lines"], row["fulfilment_percent"],
         row["average_lead_days"], row["dated_completed"], row["on_time_percent"])
        for row in report["deliveries"]))
    content = BytesIO()
    workbook.save(content)
    return content.getvalue()
