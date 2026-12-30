from io import BytesIO

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe
from openpyxl import Workbook

from .models import Invoice, PurchaseOrder, ShoppingList, StockMovement, Supplier
from .services.exports import _append_streaming_sheet
from .services.purchases import (
    create_purchase_order,
    delivery_progress,
    link_receipt,
    order_progress,
    remaining_list_items,
)


class OrderReceiptForm(forms.Form):
    invoice = forms.ModelChoiceField(label="Document verificat", queryset=Invoice.objects.none())
    received_on = forms.DateField(label="Data recepției", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def __init__(self, *args, order, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["invoice"].queryset = Invoice.objects.filter(
            supplier=order.supplier, receive_into_stock=True, purchase_receipt__isnull=True,
            lines__stock_movement__reason=StockMovement.Reason.RECEIPT,
            lines__stock_movement__inventory_item__product_id__in=order.lines.values("product_id"),
        ).exclude(document_type=Invoice.DocumentType.PRICE_LIST).exclude(lines__needs_review=True).distinct().order_by("-issued_at", "-pk")
        self.fields["received_on"].initial = timezone.localdate()


def order_index(request):
    status = request.GET.get("status", "")
    orders = PurchaseOrder.objects.select_related("supplier", "shopping_list")
    if status == "draft":
        orders = orders.filter(canceled=False, sent_at__isnull=True)
    elif status in {"overdue", "incoming"}:
        deliveries = delivery_progress(orders.filter(canceled=False, sent_at__isnull=False))
        orders = orders.filter(pk__in=[
            row["order"].pk for row in deliveries
            if not row["completed_on"] and row["overdue"] == (status == "overdue")
        ])
    page = Paginator(orders, 25).get_page(request.GET.get("page"))
    return render(request, "comparator/purchase_orders.html", {
        "page_obj": page, "orders": [order_progress(order) for order in page],
        "status": status, "page_query": f"status={status}" if status in {"draft", "overdue", "incoming"} else "",
    })


def order_create(request, pk):
    shopping_list = get_object_or_404(ShoppingList, pk=pk)
    items = remaining_list_items(shopping_list)

    class OrderForm(forms.Form):
        supplier = forms.ModelChoiceField(label="Furnizor", queryset=Supplier.objects.order_by("name"))
        expected_on = forms.DateField(label="Livrare estimată", required=False, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
        products = forms.TypedMultipleChoiceField(label="Produse și cantități minime", coerce=int, widget=forms.CheckboxSelectMultiple)

        def clean_expected_on(self):
            value = self.cleaned_data["expected_on"]
            if value and value < timezone.localdate():
                raise forms.ValidationError("Data estimată nu poate fi în trecut.")
            return value

    form = OrderForm(request.POST or None)
    form.fields["products"].choices = [
        (item.pk, f"{item.product.name} · {quantity.normalize():f} {item.product.base_unit}")
        for item, quantity in items
    ]
    if request.method == "POST" and form.is_valid():
        try:
            order = create_purchase_order(
                shopping_list, form.cleaned_data["supplier"], form.cleaned_data["products"],
                form.cleaned_data["expected_on"],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Comanda a fost creată.")
            return redirect("comparator:purchase_order_detail", pk=order.pk)
    return render(request, "comparator/purchase_order_create.html", {"form": form, "shopping_list": shopping_list})


def order_detail(request, pk):
    order = get_object_or_404(PurchaseOrder.objects.select_related("supplier", "shopping_list"), pk=pk)
    progress = order_progress(order)
    form = OrderReceiptForm(request.POST or None, order=order)
    if request.method == "POST" and form.is_valid():
        try:
            link_receipt(order, form.cleaned_data["invoice"], form.cleaned_data["received_on"])
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Recepția a fost asociată comenzii.")
            return redirect("comparator:purchase_order_detail", pk=pk)
    return render(request, "comparator/purchase_order_detail.html", {
        **progress, "form": form,
    })


@require_POST
@transaction.atomic
def order_action(request, pk):
    order = get_object_or_404(PurchaseOrder.objects.select_for_update(), pk=pk)
    action = request.POST.get("action")
    if action == "send" and not order.canceled and not order.sent_at:
        order.sent_at = timezone.now()
        order.save(update_fields=["sent_at"])
        messages.success(request, "Comanda a fost marcată ca trimisă.")
    elif action == "cancel" and not order.canceled and not order.receipts.exists():
        order.canceled = True
        order.save(update_fields=["canceled"])
        messages.success(request, "Comanda a fost anulată.")
    elif action == "unlink" and not order.canceled:
        receipt_id = forms.IntegerField(min_value=1, max_value=2**63 - 1)
        try:
            receipt_id = receipt_id.clean(request.POST.get("receipt"))
        except ValidationError:
            messages.error(request, "Recepție invalidă.")
            return redirect("comparator:purchase_order_detail", pk=pk)
        receipt = get_object_or_404(order.receipts, pk=receipt_id)
        receipt.delete()
        messages.success(request, "Asocierea a fost eliminată. Stocul este păstrat.")
    else:
        messages.error(request, "Acțiunea nu este disponibilă pentru această comandă.")
    return redirect("comparator:purchase_order_detail", pk=pk)



@require_safe
def order_export(request, pk):
    order = get_object_or_404(PurchaseOrder.objects.select_related("supplier"), pk=pk)
    workbook = Workbook(write_only=True)
    _append_streaming_sheet(workbook, "Comandă", ["Câmp", "Valoare"], [
        ("Comandă", order.pk), ("Furnizor", order.supplier.name),
        ("Creată", order.created_at), ("Trimisă", order.sent_at),
        ("Livrare estimată", order.expected_on), ("Anulată", "Da" if order.canceled else "Nu"),
    ])
    _append_streaming_sheet(workbook, "Produse", ["Produs", "EAN", "Cantitate", "Unitate", "Estimare cu TVA"], (
        (line.product.name, line.product.ean, line.quantity, line.product.base_unit, line.estimated_total)
        for line in order.lines.select_related("product")
    ))
    content = BytesIO()
    workbook.save(content)
    response = HttpResponse(content.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="comanda-{order.pk}.xlsx"'
    return response
