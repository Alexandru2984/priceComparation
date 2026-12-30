from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .forms import (
    InventoryItemForm,
    InventoryLotForm,
    SalesImportLineForm,
    SalesImportUploadForm,
    ShoppingListForm,
    ShoppingListItemForm,
    StockCountForm,
    StockMovementForm,
)
from .models import (
    InventoryItem,
    InventoryLot,
    SalesImport,
    SalesImportLine,
    ShoppingList,
    ShoppingListItem,
    StockMovement,
)
from .services.insights import optimize_shopping_list, profitability_summary, source_option_prefetches
from .services.inventory import (
    allocate_inventory_lot,
    create_replenishment_list,
    inventory_intelligence,
    inventory_with_balance,
    lots_with_balance,
    record_stock_count,
    record_stock_movement,
    release_inventory_lot,
)
from .services.purchases import incoming_purchase_quantities
from .services.sales_imports import apply_sales_import, parse_sales_file


def _page_query(request):
    query = request.GET.copy()
    query.pop("page", None)
    return query.urlencode()


def shopping_list_index(request):
    form = ShoppingListForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        shopping_list = form.save()
        return redirect("comparator:shopping_list_detail", pk=shopping_list.pk)
    status = request.GET.get("status", "open")
    if status not in {"open", "archived", "all"}:
        status = "open"
    query = request.GET.get("q", "").strip()[:100]
    lists = ShoppingList.objects.annotate(item_count=Count("items")).order_by("-created_at", "-pk")
    if status != "all":
        lists = lists.filter(archived=status == "archived")
    if query:
        lists = lists.filter(name__icontains=query)
    page_obj = Paginator(lists, 25).get_page(request.GET.get("page"))
    return render(request, "comparator/shopping_list_index.html", {
        "lists": page_obj, "form": form, "status": status, "query": query,
        "page_obj": page_obj, "page_query": _page_query(request),
    })


@transaction.atomic
def shopping_list_detail(request, pk):
    lists = ShoppingList.objects.select_for_update() if request.method == "POST" else ShoppingList.objects.all()
    shopping_list = get_object_or_404(lists, pk=pk)
    if request.method == "POST" and shopping_list.archived:
        raise PermissionDenied("Redeschide lista înainte de a modifica articolele.")
    form = ShoppingListItemForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.shopping_list = shopping_list
        ShoppingListItem.objects.update_or_create(
            shopping_list=shopping_list,
            product=item.product,
            defaults={
                "quantity": item.quantity,
                "priority": item.priority,
                "purchased": item.purchased,
            },
        )
        messages.success(request, "Produsul a fost adăugat în listă.")
        return redirect("comparator:shopping_list_detail", pk=pk)
    analysis = optimize_shopping_list(shopping_list)
    return render(
        request,
        "comparator/shopping_list_detail.html",
        {
            "shopping_list": shopping_list,
            "rows": analysis["rows"],
            "form": form,
            "estimated_total": analysis["total"],
            "potential_saving": analysis["potential_saving"],
            "orders": analysis["orders"],
            "budget_remaining": analysis["budget_remaining"],
            "deferred_count": analysis["deferred_count"],
            "has_minimum_warnings": analysis["has_minimum_warnings"],
        },
    )


@transaction.atomic
def shopping_list_edit(request, pk):
    lists = ShoppingList.objects.select_for_update() if request.method == "POST" else ShoppingList.objects.all()
    shopping_list = get_object_or_404(lists, pk=pk)
    if shopping_list.archived:
        raise PermissionDenied("Redeschide lista înainte de a o modifica.")
    form = ShoppingListForm(request.POST or None, instance=shopping_list)
    if form.is_valid():
        form.save()
        messages.success(request, "Lista și bugetul au fost actualizate.")
        return redirect("comparator:shopping_list_detail", pk=pk)
    return render(request, "comparator/form.html", {"form": form, "title": "Editează lista și bugetul"})



@transaction.atomic
def shopping_list_archive(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    state = request.POST.get("state")
    if state not in {"archived", "open"}:
        return HttpResponseBadRequest("Stare listă invalidă.")
    shopping_list = get_object_or_404(ShoppingList.objects.select_for_update(), pk=pk)
    shopping_list.archived = state == "archived"
    shopping_list.save(update_fields=["archived"])
    messages.success(request, "Lista a fost arhivată." if shopping_list.archived else "Lista a fost redeschisă.")
    return redirect("comparator:shopping_list_detail", pk=pk)


@transaction.atomic
def shopping_list_duplicate(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    original = get_object_or_404(ShoppingList.objects.select_for_update(), pk=pk)
    duplicate = ShoppingList.objects.create(name=f"Copie: {original.name}"[:180], budget_gross=original.budget_gross)
    ShoppingListItem.objects.bulk_create([
        ShoppingListItem(shopping_list=duplicate, product_id=item.product_id, quantity=item.quantity, priority=item.priority)
        for item in original.items.all()
    ])
    messages.success(request, "Lista a fost copiată. Poți începe o comandă nouă.")
    return redirect("comparator:shopping_list_detail", pk=duplicate.pk)


@transaction.atomic
def shopping_list_item_toggle(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    item = get_object_or_404(ShoppingListItem, pk=pk)
    shopping_list = get_object_or_404(ShoppingList.objects.select_for_update(), pk=item.shopping_list_id)
    if shopping_list.archived:
        raise PermissionDenied("Lista este arhivată.")
    item = get_object_or_404(ShoppingListItem, pk=pk)
    item.purchased = not item.purchased
    item.save(update_fields=["purchased"])
    return redirect("comparator:shopping_list_detail", pk=item.shopping_list_id)


@transaction.atomic
def shopping_list_item_delete(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    item = get_object_or_404(ShoppingListItem, pk=pk)
    shopping_list = get_object_or_404(ShoppingList.objects.select_for_update(), pk=item.shopping_list_id)
    if shopping_list.archived:
        raise PermissionDenied("Lista este arhivată.")
    item = get_object_or_404(ShoppingListItem, pk=pk)
    list_id = item.shopping_list_id
    item.delete()
    return redirect("comparator:shopping_list_detail", pk=list_id)


def inventory_index(request):
    if request.method == "POST" and not request.user.is_superuser:
        raise PermissionDenied("Configurarea stocului necesită rolul de administrator PriceMatch.")
    instance = None
    posted_product = request.POST.get("product", "") if request.method == "POST" else ""
    if posted_product.isdigit():
        instance = InventoryItem.objects.filter(product_id=posted_product).first()
    form = InventoryItemForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Politica de stoc a fost salvată.")
        return redirect("comparator:inventory_index")
    query = request.GET.get("q", "").strip()[:100]
    status = request.GET.get("status", "reorder" if request.GET.get("low") == "1" else "all")
    if status not in {"all", "reorder", "expiry", "conflict"}:
        status = "all"
    periods = (7, 30, 90)
    days = next((period for period in periods if request.GET.get("days") == str(period)), 30)
    stock = InventoryItem.objects.filter(active=True)
    if query:
        stock = stock.filter(Q(product__name__icontains=query) | Q(product__ean__icontains=query))
    rows = inventory_intelligence(inventory_with_balance(stock), days)
    incoming = incoming_purchase_quantities()
    for row in rows:
        row["incoming"] = incoming[row["item"].product_id]
        row["uncovered"] = max(row["required"] - row["incoming"], Decimal("0"))
    low_count = sum(row["needs_reorder"] for row in rows)
    expiry_count = sum(bool(row["expired"] or row["expiring"]) for row in rows)
    conflict_count = sum(row["allocation_conflict"] for row in rows)
    if status == "reorder":
        rows = [row for row in rows if row["uncovered"] > 0 and not row["allocation_conflict"]]
    elif status == "expiry":
        rows = [row for row in rows if row["expired"] or row["expiring"]]
    elif status == "conflict":
        rows = [row for row in rows if row["allocation_conflict"]]
    page_obj = Paginator(rows, 100).get_page(request.GET.get("page"))
    return render(request, "comparator/inventory_list.html", {
        "form": form, "items": page_obj, "page_obj": page_obj, "page_query": _page_query(request),
        "status": status, "query": query, "days": days, "periods": periods,
        "low_count": low_count, "expiry_count": expiry_count, "conflict_count": conflict_count,
        "recent_movements": StockMovement.objects.select_related("inventory_item__product", "lot")[:12],
    })


def _inventory_detail(request, item, lot_form=None, count_form=None, status=200):
    row = inventory_intelligence([item])[0]
    lots = list(lots_with_balance(item.lots.all()))
    today = timezone.localdate()
    movements = item.movements.select_related("lot", "created_by", "invoice_line__invoice")
    page_obj = Paginator(movements, 50).get_page(request.GET.get("page"))
    return render(request, "comparator/inventory_detail.html", {
        "item": item, "row": row, "lots": lots, "today": today,
        "expiry_cutoff": today + timedelta(days=7), "page_obj": page_obj, "page_query": _page_query(request),
        "lot_form": lot_form if lot_form is not None else InventoryLotForm(prefix="lot"),
        "count_form": count_form if count_form is not None else StockCountForm(prefix="count"),
    }, status=status)


def inventory_item_detail(request, pk):
    item = get_object_or_404(inventory_with_balance(InventoryItem.objects.all()), pk=pk)
    return _inventory_detail(request, item)


def inventory_lot_create(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    item = get_object_or_404(InventoryItem.objects.select_related("product"), pk=pk)
    form = InventoryLotForm(request.POST, prefix="lot")
    if form.is_valid():
        values = form.cleaned_data
        try:
            allocate_inventory_lot(item, code=values["code"], expires_on=values["expires_on"], quantity=values["assigned_quantity"])
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Lotul a fost alocat din stocul existent.")
            return redirect("comparator:inventory_item_detail", pk=pk)
    return _inventory_detail(request, item, lot_form=form, status=400)


def inventory_lot_release(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    lot = get_object_or_404(InventoryLot, pk=pk)
    if release_inventory_lot(lot):
        messages.success(request, "Alocarea a fost eliberată. Cantitatea totală din stoc a rămas aceeași.")
    return redirect("comparator:inventory_item_detail", pk=lot.inventory_item_id)


def inventory_count_record(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    item = get_object_or_404(InventoryItem.objects.select_related("product"), pk=pk)
    form = StockCountForm(request.POST, prefix="count")
    if form.is_valid():
        try:
            movement = record_stock_count(item, user=request.user, **form.cleaned_data)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Inventarul a fost actualizat." if movement else "Stocul fizic corespunde evidenței.")
            return redirect("comparator:inventory_item_detail", pk=pk)
    return _inventory_detail(request, item, count_form=form, status=400)


def sales_import_create(request):
    form = SalesImportUploadForm(request.POST or None, request.FILES or None, initial={"default_date": date.today()})
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        try:
            file_hash, rows = parse_sales_file(upload, form.cleaned_data["default_date"])
        except (ValueError, OSError) as exc:
            form.add_error("file", str(exc))
        else:
            sales_import = SalesImport.objects.create(
                original_filename=Path(upload.name).name[:255],
                file_hash=file_hash,
                row_count=len(rows),
                warning_count=sum(bool(row["error"]) or row["match_score"] < 75 for row in rows),
                created_by=request.user,
            )
            SalesImportLine.objects.bulk_create([SalesImportLine(sales_import=sales_import, **row) for row in rows])
            return redirect("comparator:sales_import_detail", pk=sales_import.pk)
    imports = SalesImport.objects.select_related("created_by")[:20]
    return render(request, "comparator/sales_import_create.html", {"form": form, "imports": imports})


def sales_import_detail(request, pk):
    sales_import = get_object_or_404(SalesImport.objects.select_related("created_by"), pk=pk)
    lines = sales_import.lines.select_related("product", "product__inventory")
    return render(
        request,
        "comparator/sales_import_detail.html",
        {"sales_import": sales_import, "lines": lines},
    )


def sales_import_line_edit(request, pk):
    line = get_object_or_404(SalesImportLine.objects.select_related("sales_import", "product"), pk=pk)
    if line.applied_at:
        messages.error(request, "O linie deja aplicată nu mai poate fi modificată.")
        return redirect("comparator:sales_import_detail", pk=line.sales_import_id)
    form = SalesImportLineForm(request.POST or None, instance=line)
    if form.is_valid():
        line = form.save(commit=False)
        if line.product_id and line.quantity > 0 and line.sold_at:
            line.error = ""
            line.match_score = 100
        line.save()
        messages.success(request, "Linia POS a fost actualizată.")
        return redirect("comparator:sales_import_detail", pk=line.sales_import_id)
    return render(request, "comparator/form.html", {"form": form, "title": "Corectează linia POS"})


def sales_import_apply(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    sales_import = get_object_or_404(SalesImport, pk=pk)
    result = apply_sales_import(sales_import)
    messages.success(
        request,
        f"Vânzări aplicate: {result['applied']}; duplicate ignorate: {result['duplicates']}; de rezolvat: {result['pending']}.",
    )
    return redirect("comparator:sales_import_detail", pk=pk)


def inventory_item_edit(request, pk):
    item = get_object_or_404(InventoryItem, pk=pk)
    form = InventoryItemForm(request.POST or None, instance=item)
    if form.is_valid():
        form.save()
        messages.success(request, "Politica de stoc a fost actualizată.")
        return redirect("comparator:inventory_index")
    return render(request, "comparator/form.html", {"form": form, "title": "Editează politica de stoc"})


def margin_analysis(request):
    query = request.GET.get("q", "").strip()
    items = (
        InventoryItem.objects.select_related("product")
        .prefetch_related(*source_option_prefetches("product__"))
        .filter(active=True)
    )
    if query:
        items = items.filter(Q(product__name__icontains=query) | Q(product__brand__icontains=query))
    summary = profitability_summary(items)
    status_order = {"LOSS": 0, "BELOW_TARGET": 1, "INCOMPLETE": 2, "ON_TARGET": 3}
    summary["rows"].sort(
        key=lambda row: (
            status_order[row[1]["status"]],
            row[1]["margin_percent"] if row[1]["margin_percent"] is not None else Decimal("0"),
            row[0].product.name,
        )
    )
    return render(request, "comparator/margin_analysis.html", {"summary": summary, "query": query})


def stock_movement_create(request, pk):
    item = get_object_or_404(InventoryItem.objects.select_related("product"), pk=pk)
    initial_lot = request.GET.get("lot", "")
    form = StockMovementForm(
        request.POST or None, inventory_item=item,
        initial={"lot": initial_lot if initial_lot.isascii() and initial_lot.isdigit() and len(initial_lot) <= 18 else None},
    )
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        lot = values["lot"]
        try:
            record_stock_movement(
                item, delta=values["quantity_delta"], reason=values["reason"], note=values["note"],
                user=request.user, lot_id=lot.pk if lot else None,
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Mișcarea de stoc a fost înregistrată.")
            return redirect("comparator:inventory_item_detail", pk=item.pk)
    return render(
        request,
        "comparator/form.html",
        {"form": form, "title": f"Mișcare stoc · {item.product.name}"},
    )


def inventory_replenishment_create(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    days = next((period for period in (7, 30, 90) if request.POST.get("days") == str(period)), 30)
    shopping_list = create_replenishment_list(days=days)
    if not shopping_list:
        messages.info(request, "Niciun produs nu necesită reaprovizionare pe baza stocului disponibil.")
        return redirect("comparator:inventory_index")
    messages.success(request, f"Lista «{shopping_list.name}» a fost generată din stoc.")
    return redirect("comparator:shopping_list_detail", pk=shopping_list.pk)
