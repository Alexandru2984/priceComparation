from collections import defaultdict
from decimal import ROUND_CEILING, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from comparator.models import (
    Invoice,
    InvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReceipt,
    ShoppingList,
    StockMovement,
)

from .insights import current_source_options, source_option_prefetches
from .invoices import prime_invoice_merchandise_totals


def remaining_list_items(shopping_list):
    ordered = {
        row["product_id"]: row["total"]
        for row in PurchaseOrderLine.objects.filter(order__shopping_list=shopping_list, order__canceled=False)
        .values("product_id").annotate(total=Sum("quantity"))
    }
    return [
        (item, item.quantity - ordered.get(item.product_id, Decimal("0")))
        for item in shopping_list.items.filter(purchased=False).select_related("product")
        .prefetch_related(*source_option_prefetches("product__"))
        if item.quantity > ordered.get(item.product_id, Decimal("0"))
    ]


@transaction.atomic
def create_purchase_order(shopping_list, supplier, item_ids, expected_on=None):
    shopping_list = ShoppingList.objects.select_for_update().get(pk=shopping_list.pk)
    if shopping_list.archived:
        raise ValidationError("Redeschide lista înainte de a crea comenzi.")
    selected = set(item_ids)
    available = {item.pk: (item, quantity) for item, quantity in remaining_list_items(shopping_list)}
    if not selected or not selected <= available.keys():
        raise ValidationError("Selecția nu mai este disponibilă. Reîncarcă lista de produse.")
    order = PurchaseOrder.objects.create(
        shopping_list=shopping_list, supplier=supplier, expected_on=expected_on,
    )
    for pk in sorted(selected):
        item, quantity = available[pk]
        option = next((
            option for option in current_source_options(item.product, quantity)
            if option.get("supplier_id") == supplier.pk or (supplier.is_metro and option["kind"] == "METRO")
        ), None)
        if option:
            quantity = option["package_count"] * option["package_quantity"]
        line = PurchaseOrderLine(
            order=order, product=item.product,
            quantity=quantity.quantize(Decimal("0.001"), rounding=ROUND_CEILING),
            estimated_total=option["total"].quantize(Decimal("0.01")) if option else None,
        )
        try:
            line.full_clean()
        except ValidationError as exc:
            raise ValidationError(exc.messages) from exc
        line.save()
    return order


def order_progress(order):
    receipts = list(order.receipts.select_related("invoice", "invoice__supplier"))
    quantities = defaultdict(Decimal)
    received_cost = defaultdict(Decimal)
    valid_invoice_ids = [
        receipt.invoice_id for receipt in receipts
        if receipt.invoice.supplier_id == order.supplier_id and receipt.invoice.receive_into_stock
        and receipt.invoice.document_type != Invoice.DocumentType.PRICE_LIST
    ]
    invoice_lines = {
        line.pk: line for line in prime_invoice_merchandise_totals(
            InvoiceLine.objects.filter(invoice_id__in=valid_invoice_ids).select_related("invoice")
        )
    }
    movements = StockMovement.objects.filter(
        invoice_line__invoice_id__in=valid_invoice_ids, reason=StockMovement.Reason.RECEIPT,
        invoice_line__needs_review=False,
        invoice_line__base_unit=F("inventory_item__product__base_unit"),
        invoice_line__matched_product_id=F("inventory_item__product_id"),
    ).select_related("inventory_item__product", "invoice_line__invoice")
    # Use the same receipt ledger as inventory; linking an invoice never creates another movement.
    for movement in movements:
        product_id = movement.inventory_item.product_id
        quantities[product_id] += movement.quantity_delta
        source_line = invoice_lines.get(movement.invoice_line_id, movement.invoice_line)
        received_cost[product_id] += source_line.landed_total_gross
    products = {movement.inventory_item.product_id: movement.inventory_item.product for movement in movements}
    rows = []
    for line in order.lines.select_related("product"):
        received = quantities.pop(line.product_id, Decimal("0"))
        rows.append({
            "line": line, "received": received, "difference": received - line.quantity,
            "actual_cost": received_cost.get(line.product_id),
        })
    complete = bool(rows) and all(row["difference"] >= 0 for row in rows)
    partial = any(row["received"] > 0 for row in rows)
    status = (
        "Anulată" if order.canceled else "Recepționată" if complete else
        "Parțială" if partial else "Trimisă" if order.sent_at else "Ciornă"
    )
    return {
        "order": order, "rows": rows, "status": status, "complete": complete,
        "receipts": receipts, "extra": [(products[pk], quantity) for pk, quantity in quantities.items()],
        "invalid_receipts": len(receipts) - len(valid_invoice_ids),
        "overdue": bool(order.sent_at and not order.canceled and not complete
                        and order.expected_on and order.expected_on < timezone.localdate()),
    }


@transaction.atomic
def link_receipt(order, invoice, received_on):
    order = PurchaseOrder.objects.select_for_update().get(pk=order.pk)
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if order.canceled or not order.sent_at:
        raise ValidationError("Comanda trebuie să fie trimisă și activă.")
    if not timezone.localtime(order.sent_at).date() <= received_on <= timezone.localdate():
        raise ValidationError("Data recepției trebuie să fie între data trimiterii și astăzi.")
    if (
        invoice.supplier_id != order.supplier_id or not invoice.receive_into_stock
        or invoice.document_type == Invoice.DocumentType.PRICE_LIST
        or invoice.processing_jobs.filter(status__in=["PENDING", "RUNNING"]).exists()
        or invoice.lines.filter(
            Q(needs_review=True) | Q(matched_product__isnull=True) | ~Q(base_unit=F("matched_product__base_unit"))
        ).exists()
        or not StockMovement.objects.filter(
            invoice_line__invoice=invoice, reason=StockMovement.Reason.RECEIPT,
            inventory_item__product_id__in=order.lines.values("product_id"),
            invoice_line__base_unit=F("inventory_item__product__base_unit"),
            invoice_line__matched_product_id=F("inventory_item__product_id"),
        ).exists()
    ):
        raise ValidationError("Alege un document verificat, de la același furnizor, recepționat în stoc.")
    if PurchaseReceipt.objects.filter(invoice=invoice).exists():
        raise ValidationError("Documentul este deja asociat unei comenzi.")
    return PurchaseReceipt.objects.create(order=order, invoice=invoice, received_on=received_on)


def delivery_progress(orders, through=None):
    """Summarize dated fulfilment for a batch of orders in ledger base units."""
    orders = list(orders.prefetch_related("lines"))
    deliveries = defaultdict(lambda: defaultdict(dict))
    observations = StockMovement.objects.filter(
        invoice_line__invoice__purchase_receipt__order_id__in=[order.pk for order in orders],
        invoice_line__invoice__purchase_receipt__received_on__lte=through or timezone.localdate(),
        reason=StockMovement.Reason.RECEIPT,
        invoice_line__needs_review=False,
        invoice_line__base_unit=F("inventory_item__product__base_unit"),
        invoice_line__matched_product_id=F("inventory_item__product_id"),
        invoice_line__invoice__receive_into_stock=True,
        invoice_line__invoice__supplier_id=F("invoice_line__invoice__purchase_receipt__order__supplier_id"),
    ).exclude(invoice_line__invoice__document_type=Invoice.DocumentType.PRICE_LIST).values(
        "invoice_line__invoice__purchase_receipt__order_id",
        "invoice_line__invoice__purchase_receipt__received_on",
        "inventory_item__product_id",
    ).annotate(quantity=Sum("quantity_delta")).order_by()
    for row in observations:
        deliveries[row["invoice_line__invoice__purchase_receipt__order_id"]][
            row["invoice_line__invoice__purchase_receipt__received_on"]
        ][row["inventory_item__product_id"]] = row["quantity"]

    results = []
    for order in orders:
        requested = {line.product_id: line.quantity for line in order.lines.all()}
        totals = defaultdict(Decimal)
        completed_on = None
        first_receipt = None
        for received_on, quantities in sorted(deliveries[order.pk].items()):
            for product_id, quantity in quantities.items():
                if product_id in requested:
                    totals[product_id] += quantity
                    if first_receipt is None and quantity > 0:
                        first_receipt = received_on
            if requested and all(totals[pk] >= quantity for pk, quantity in requested.items()):
                completed_on = completed_on or received_on
        fulfilled = sum(totals[pk] >= quantity for pk, quantity in requested.items())
        results.append({
            "order": order, "completed_on": completed_on, "first_receipt": first_receipt,
            "ordered_lines": len(requested), "fulfilled_lines": fulfilled,
            "outstanding_quantities": {pk: quantity - totals[pk] for pk, quantity in requested.items() if quantity > totals[pk]},
            "overdue": bool(order.sent_at and not order.canceled and not completed_on
                            and order.expected_on and order.expected_on < (through or timezone.localdate())),
        })
    return results


def incoming_purchase_quantities():
    quantities = defaultdict(Decimal)
    orders = PurchaseOrder.objects.filter(canceled=False, sent_at__isnull=False)
    for delivery in delivery_progress(orders):
        for product_id, quantity in delivery["outstanding_quantities"].items():
            quantities[product_id] += quantity
    return quantities
