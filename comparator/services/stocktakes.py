from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from comparator.models import InventoryItem, StockMovement, StocktakeLine, StocktakeSession

from .inventory import _allocated_quantity, record_stock_count


@transaction.atomic
def save_stocktake_count(session, item, counted_quantity, expected_quantity, note=""):
    session = StocktakeSession.objects.select_for_update().get(pk=session.pk)
    item = InventoryItem.objects.select_for_update().select_related("product").get(pk=item.pk)
    if session.status != StocktakeSession.Status.OPEN or not item.active:
        raise ValidationError("Inventarul sau produsul nu mai este activ.")
    if item.current_quantity != expected_quantity:
        raise ValidationError("Stocul s-a modificat în timpul numărării. Numără din nou produsul.")
    counted_quantity = StocktakeLine._meta.get_field("counted_quantity").clean(counted_quantity, None)
    if counted_quantity < 0:
        raise ValidationError("Cantitatea numărată nu poate fi negativă.")
    line, _ = StocktakeLine.objects.update_or_create(
        session=session, item=item, defaults={
            "expected_quantity": expected_quantity, "counted_quantity": counted_quantity, "note": note,
        },
    )
    return line


@transaction.atomic
def apply_stocktake(session, user):
    session = StocktakeSession.objects.select_for_update().get(pk=session.pk)
    if session.status != StocktakeSession.Status.OPEN:
        raise ValidationError("Inventarul a fost deja închis.")
    lines = list(session.lines.order_by("item_id"))
    if not lines:
        raise ValidationError("Înregistrează cel puțin o numărătoare.")
    items = {
        item.pk: item for item in InventoryItem.objects.select_for_update()
        .filter(pk__in=[line.item_id for line in lines]).order_by("pk")
    }
    # Revalidate under the same row locks used by ledger and lot mutations.
    for line in lines:
        item = items[line.item_id]
        if not item.active or item.current_quantity != line.expected_quantity:
            raise ValidationError(f"Stocul produsului {item.product.name} s-a modificat. Repetă numărătoarea.")
        if line.counted_quantity < _allocated_quantity(item):
            raise ValidationError(f"Numărătoarea pentru {item.product.name} este sub cantitatea alocată loturilor. Verifică loturile.")
        StockMovement._meta.get_field("quantity_delta").clean(line.difference, None)
    for line in lines:
        movement = record_stock_count(
            items[line.item_id], counted_quantity=line.counted_quantity,
            note=f"#{session.pk} {session.name} {line.note}", user=user,
        )
        line.movement = movement
        line.save(update_fields=["movement"])
    session.status = StocktakeSession.Status.COMPLETED
    session.completed_at = timezone.now()
    session.completed_by = user
    session.save(update_fields=["status", "completed_at", "completed_by"])
