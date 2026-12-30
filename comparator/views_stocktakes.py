from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import InventoryItem, ProductCode, StocktakeSession
from .services.barcodes import normalize_barcode
from .services.inventory import inventory_with_balance
from .services.stocktakes import apply_stocktake, save_stocktake_count


class StocktakeForm(forms.ModelForm):
    class Meta:
        model = StocktakeSession
        fields = ["name"]
        labels = {"name": "Denumire inventar"}


class CountForm(forms.Form):
    counted = forms.DecimalField(label="Cantitate fizică", max_digits=14, decimal_places=3, min_value=0,
                                 widget=forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.001", "autofocus": True}))
    note = forms.CharField(label="Observații", max_length=180, required=False)
    snapshot = forms.CharField(widget=forms.HiddenInput, max_length=500)


def stocktake_index(request):
    form = StocktakeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        session = form.save(commit=False)
        session.created_by = request.user
        session.save()
        return redirect("comparator:stocktake_detail", pk=session.pk)
    page = Paginator(StocktakeSession.objects.annotate(line_count=Count("lines")), 25).get_page(request.GET.get("page"))
    return render(request, "comparator/stocktake_index.html", {"page_obj": page, "sessions": page, "form": form})


def stocktake_detail(request, pk):
    session = get_object_or_404(StocktakeSession, pk=pk)
    query = request.GET.get("q", "").strip()[:100]
    product = forms.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
    try:
        product_id = product.clean(request.GET.get("product"))
    except ValidationError:
        product_id = None
    if product_id and session.status == StocktakeSession.Status.OPEN:
        item = InventoryItem.objects.filter(product_id=product_id, active=True).first()
        if item:
            return redirect("comparator:stocktake_count", pk=pk, item_pk=item.pk)
        messages.warning(request, "Produsul scanat nu este activ în gestiune.")
    candidates = InventoryItem.objects.none()
    if query and session.status == StocktakeSession.Status.OPEN:
        code = normalize_barcode(query)
        candidates = InventoryItem.objects.filter(active=True).select_related("product").filter(
            Q(product__name__icontains=query) | Q(product__ean=code) |
            Q(product__codes__kind=ProductCode.Kind.EAN, product__codes__supplier__isnull=True, product__codes__code=code)
        ).distinct() if code else InventoryItem.objects.filter(active=True, product__name__icontains=query).select_related("product")
    lines = list(session.lines.select_related("item__product"))
    balances = {
        item.pk: item.current_quantity for item in inventory_with_balance(InventoryItem.objects.filter(pk__in=[line.item_id for line in lines]))
    } if session.status == StocktakeSession.Status.OPEN else {}
    rows = [(line, line.item_id in balances and balances[line.item_id] != line.expected_quantity) for line in lines]
    page = Paginator(rows, 40).get_page(request.GET.get("page"))
    return render(request, "comparator/stocktake_detail.html", {
        "session": session, "page_obj": page, "query": query, "candidates": candidates[:30],
        "rows": page,
        "counted_count": len(lines), "difference_count": sum(bool(line.difference) for line in lines),
        "has_conflict": any(balances.get(line.item_id, line.expected_quantity) != line.expected_quantity for line in lines),
    })


def stocktake_count(request, pk, item_pk):
    session = get_object_or_404(StocktakeSession, pk=pk, status=StocktakeSession.Status.OPEN)
    item = get_object_or_404(InventoryItem.objects.select_related("product"), pk=item_pk, active=True)
    previous = session.lines.filter(item=item).first()
    snapshot = signing.dumps([session.pk, item.pk, str(item.current_quantity)], salt="stocktake-count")
    form = CountForm(request.POST or None, initial={
        "snapshot": snapshot, "counted": previous.counted_quantity if previous else None,
        "note": previous.note if previous else "",
    })
    if request.method == "POST" and form.is_valid():
        try:
            session_id, signed_item_id, quantity = signing.loads(form.cleaned_data["snapshot"], salt="stocktake-count", max_age=3600)
            if (session_id, signed_item_id) != (session.pk, item.pk):
                raise signing.BadSignature
            save_stocktake_count(session, item, form.cleaned_data["counted"], Decimal(quantity), form.cleaned_data["note"])
        except signing.BadSignature:
            messages.error(request, "Formularul a expirat. Numără din nou produsul.")
            return redirect("comparator:stocktake_count", pk=pk, item_pk=item_pk)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect("comparator:stocktake_count", pk=pk, item_pk=item_pk)
        else:
            messages.success(request, f"Numărătoare salvată pentru {item.product.name}.")
            return redirect("comparator:stocktake_detail", pk=pk)
    return render(request, "comparator/stocktake_count.html", {"session": session, "item": item, "form": form})


@require_POST
@transaction.atomic
def stocktake_close(request, pk):
    session = get_object_or_404(StocktakeSession.objects.select_for_update(), pk=pk)
    action = request.POST.get("action")
    if action == "apply":
        try:
            apply_stocktake(session, request.user)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "Inventarul a fost aplicat în registrul de stoc.")
    elif action == "cancel" and session.status == StocktakeSession.Status.OPEN:
        session.status = StocktakeSession.Status.CANCELED
        session.completed_at = timezone.now()
        session.completed_by = request.user
        session.save(update_fields=["status", "completed_at", "completed_by"])
        messages.success(request, "Inventarul a fost anulat.")
    else:
        messages.error(request, "Acțiune indisponibilă.")
    return redirect("comparator:stocktake_detail", pk=pk)



@require_POST
@transaction.atomic
def stocktake_remove(request, pk, line_pk):
    session = get_object_or_404(StocktakeSession.objects.select_for_update(), pk=pk)
    if session.status != StocktakeSession.Status.OPEN:
        messages.error(request, "Inventarul a fost deja închis.")
    else:
        line = get_object_or_404(session.lines, pk=line_pk)
        line.delete()
        messages.success(request, "Numărătoarea a fost eliminată.")
    return redirect("comparator:stocktake_detail", pk=pk)
