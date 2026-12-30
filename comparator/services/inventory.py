from collections import defaultdict
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from comparator.models import (
    BaseUnit,
    InventoryItem,
    InventoryLot,
    Invoice,
    ShoppingList,
    ShoppingListItem,
    StockMovement,
)


def inventory_with_balance(queryset=None):
    if queryset is None:
        queryset = InventoryItem.objects.all()
    return queryset.select_related("product").annotate(
        _current_quantity=Coalesce(
            Sum("movements__quantity_delta"),
            Value(Decimal("0")),
            output_field=DecimalField(max_digits=14, decimal_places=3),
        )
    )


def lock_invoice_inventory(invoice, product_ids=()):
    receipt_items = StockMovement.objects.filter(invoice_line__invoice=invoice).values("inventory_item_id")
    list(InventoryItem.objects.select_for_update().filter(
        Q(pk__in=receipt_items) | Q(product_id__in=product_ids),
    ).order_by("pk"))


@transaction.atomic
def sync_stock_from_line(line):
    existing = StockMovement.objects.filter(invoice_line=line).first()
    should_receive = (
        line.invoice.receive_into_stock
        and line.invoice.document_type != Invoice.DocumentType.PRICE_LIST
        and not line.needs_review
        and bool(line.matched_product_id)
        and line.base_unit == line.matched_product.base_unit
    )
    if not should_receive:
        if existing:
            InventoryItem.objects.select_for_update().get(pk=existing.inventory_item_id)
            existing.delete()
        return None
    inventory, _ = InventoryItem.objects.get_or_create(product=line.matched_product)
    inventory_ids = {inventory.pk}
    if existing:
        inventory_ids.add(existing.inventory_item_id)
    list(InventoryItem.objects.select_for_update().filter(pk__in=inventory_ids).order_by("pk"))
    movement, _ = StockMovement.objects.update_or_create(
        invoice_line=line,
        defaults={
            "inventory_item": inventory,
            "quantity_delta": line.total_base_quantity,
            "reason": StockMovement.Reason.RECEIPT,
            "note": f"{line.invoice.get_document_type_display()} {line.invoice.number or line.invoice_id}"[:240],
        },
    )
    return movement


@transaction.atomic
def sync_invoice_stock(invoice):
    lock_invoice_inventory(invoice, invoice.lines.values("matched_product_id"))
    synced = 0
    for line in invoice.lines.select_related("invoice", "matched_product"):
        if sync_stock_from_line(line):
            synced += 1
    if not invoice.receive_into_stock:
        StockMovement.objects.filter(invoice_line__invoice=invoice).delete()
    return synced


@transaction.atomic
def create_replenishment_list(name=None, *, days=30):
    from .purchases import incoming_purchase_quantities

    incoming = incoming_purchase_quantities()
    rows = inventory_intelligence(inventory_with_balance(InventoryItem.objects.filter(active=True)), days)
    needed = []
    for row in rows:
        item = row["item"]
        quantity = row["required"] - incoming[item.product_id]
        if quantity > 0 and not row["allocation_conflict"]:
            precision = Decimal("1") if item.product.base_unit == BaseUnit.PIECE else Decimal("0.001")
            needed.append((item, quantity.quantize(precision, rounding=ROUND_CEILING)))
    if not needed:
        return None
    shopping_list = ShoppingList.objects.create(
        name=name or f"Reaprovizionare {timezone.localdate():%d.%m.%Y}"
    )
    ShoppingListItem.objects.bulk_create(
        [
            ShoppingListItem(
                shopping_list=shopping_list,
                product=item.product,
                quantity=quantity,
            )
            for item, quantity in needed
        ]
    )
    return shopping_list


def lots_with_balance(queryset=None):
    if queryset is None:
        queryset = InventoryLot.objects.all()
    return queryset.annotate(
        _remaining_quantity=F("assigned_quantity") - F("released_quantity") + Coalesce(
            Sum("movements__quantity_delta"),
            Value(Decimal("0")),
            output_field=DecimalField(max_digits=14, decimal_places=3),
        )
    )


def inventory_intelligence(items, days=30):
    """Calculate stock coverage and batch expiry using the authoritative ledger."""
    items = list(items)
    today = timezone.localdate()
    start = today - timedelta(days=days - 1)
    ids = [item.pk for item in items]
    sales = {
        row["inventory_item_id"]: -row["total"]
        for row in StockMovement.objects.filter(
            inventory_item_id__in=ids, reason=StockMovement.Reason.SALE, quantity_delta__lt=0,
        ).filter(
            Q(sale_line__isnull=True, created_at__date__range=(start, today))
            | Q(sale_line__sold_at__date__range=(start, today))
        ).values("inventory_item_id").annotate(total=Sum("quantity_delta"))
    }
    lots = defaultdict(list)
    for lot in lots_with_balance(InventoryLot.objects.filter(inventory_item_id__in=ids)):
        lots[lot.inventory_item_id].append(lot)

    rows = []
    for item in items:
        current = item.current_quantity
        item_lots = lots[item.pk]
        remaining = [lot for lot in item_lots if lot.remaining_quantity > 0]
        allocated = sum((lot.remaining_quantity for lot in remaining), Decimal("0"))
        expired = sum((lot.remaining_quantity for lot in remaining if lot.expires_on < today), Decimal("0"))
        expiring = sum((
            lot.remaining_quantity for lot in remaining if today <= lot.expires_on <= today + timedelta(days=7)
        ), Decimal("0"))
        conflict = bool(remaining and allocated > current) or any(lot.remaining_quantity < 0 for lot in item_lots)
        sellable = current - expired
        sold = sales.get(item.pk, Decimal("0"))
        daily = sold / days if sold else None
        reorder_point = item.minimum_quantity
        target = item.target_quantity
        if daily and (item.lead_time_days or item.safety_stock_days):
            reorder_point = max(reorder_point, daily * (item.lead_time_days + item.safety_stock_days))
            target = max(target, reorder_point + daily * max(1, item.lead_time_days))
        precision = Decimal("1") if item.product.base_unit == BaseUnit.PIECE else Decimal("0.001")
        reorder_point = reorder_point.quantize(precision, rounding=ROUND_CEILING)
        target = target.quantize(precision, rounding=ROUND_CEILING)
        needs_reorder = item.active and sellable <= reorder_point
        required = max(target - sellable, Decimal("0")).quantize(precision, rounding=ROUND_CEILING) if needs_reorder else Decimal("0")
        rows.append({
            "item": item, "current": current, "sellable": sellable, "allocated": allocated,
            "unallocated": current - allocated, "expired": expired, "expiring": expiring,
            "next_expiry": min((lot.expires_on for lot in remaining), default=None),
            "lot_count": len(remaining), "allocation_conflict": conflict,
            "sold": sold, "daily_sales": daily, "coverage_days": max(sellable, Decimal("0")) / daily if daily else None,
            "reorder_point": reorder_point, "suggested_target": target,
            "needs_reorder": needs_reorder, "required": None if conflict else required,
        })
    return rows


def _allocated_quantity(item):
    return sum((
        max(lot.remaining_quantity, Decimal("0"))
        for lot in lots_with_balance(InventoryLot.objects.filter(inventory_item=item))
    ), Decimal("0"))


@transaction.atomic
def allocate_inventory_lot(item, *, code, expires_on, quantity):
    item = InventoryItem.objects.select_for_update().get(pk=item.pk)
    if not item.active:
        raise ValidationError("Politica de stoc este inactivă.")
    if quantity <= 0 or quantity > item.current_quantity - _allocated_quantity(item):
        raise ValidationError("Cantitatea lotului depășește stocul disponibil nealocat.")
    return InventoryLot.objects.create(
        inventory_item=item, code=code, expires_on=expires_on, assigned_quantity=quantity,
    )


@transaction.atomic
def release_inventory_lot(lot):
    item = InventoryItem.objects.select_for_update().get(pk=lot.inventory_item_id)
    lot = InventoryLot.objects.select_for_update().get(pk=lot.pk, inventory_item=item)
    remaining = lot.remaining_quantity
    if remaining <= 0:
        return False
    lot.released_quantity += remaining
    lot.released_at = timezone.now()
    lot.save(update_fields=["released_quantity", "released_at"])
    return True


def _validate_manual_movement(item, delta, reason, lot):
    if delta == 0:
        raise ValidationError("Modificarea nu poate fi zero.")
    if reason in (StockMovement.Reason.SALE, StockMovement.Reason.WASTE) and delta >= 0:
        raise ValidationError("Vânzările și pierderile scad stocul.")
    if reason in (StockMovement.Reason.OPENING, StockMovement.Reason.RECEIPT) and delta <= 0:
        raise ValidationError("Stocul inițial și recepțiile cresc stocul.")
    if lot is not None:
        if lot.inventory_item_id != item.pk or delta >= 0:
            raise ValidationError("Selectează un lot al acestui produs pentru o ieșire din stoc.")
        if -delta > lot.remaining_quantity:
            raise ValidationError("Cantitatea depășește stocul rămas în lot.")
        if -delta > item.current_quantity:
            raise ValidationError("Stocul total nu acoperă ieșirea din lot. Verifică inventarul.")
    elif delta < 0:
        allocated = _allocated_quantity(item)
        if allocated and -delta > item.current_quantity - allocated:
            raise ValidationError("Cantitatea depășește stocul nealocat. Selectează un lot.")


@transaction.atomic
def record_stock_movement(item, *, delta, reason, note, user=None, lot_id=None, sale_line=None, source_key=""):
    item = InventoryItem.objects.select_for_update().get(pk=item.pk)
    lot = None
    if lot_id is not None:
        lot = InventoryLot.objects.select_for_update().filter(pk=lot_id, inventory_item=item).first()
        if lot is None:
            raise ValidationError("Lotul selectat nu aparține produsului.")
    _validate_manual_movement(item, delta, reason, lot)
    return StockMovement.objects.create(
        inventory_item=item, lot=lot, quantity_delta=delta, reason=reason,
        note=note, created_by=user, sale_line=sale_line, source_key=source_key,
    )


@transaction.atomic
def record_stock_count(item, *, counted_quantity, note, user=None):
    if counted_quantity < 0:
        raise ValidationError("Cantitatea numărată trebuie să fie pozitivă sau zero.")
    item = InventoryItem.objects.select_for_update().get(pk=item.pk)
    delta = counted_quantity - item.current_quantity
    if not delta:
        return None
    _validate_manual_movement(item, delta, StockMovement.Reason.ADJUSTMENT, None)
    return StockMovement.objects.create(
        inventory_item=item, quantity_delta=delta, reason=StockMovement.Reason.ADJUSTMENT,
        note=f"Inventar fizic: {note}"[:240], created_by=user,
    )
