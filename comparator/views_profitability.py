from decimal import Decimal

from django import forms
from django.shortcuts import render

from .models import InventoryItem
from .services.insights import margin_scenario, profitability_analysis


class ScenarioForm(forms.Form):
    cost_per_base_gross = forms.DecimalField(label="Cost achiziție cu TVA / unitate de bază", min_value=0, max_digits=14, decimal_places=4)
    retail_gross = forms.DecimalField(label="Preț propus la raft cu TVA", min_value=0, max_digits=12, decimal_places=2)
    retail_unit_size = forms.DecimalField(label="Cantitate de bază per unitate vândută", min_value=Decimal("0.001"), max_digits=10, decimal_places=3, initial=1)
    purchase_vat_rate = forms.DecimalField(label="TVA achiziție %", min_value=0, max_value=100, max_digits=5, decimal_places=2, initial=0)
    retail_vat_rate = forms.DecimalField(label="TVA vânzare %", min_value=0, max_value=100, max_digits=5, decimal_places=2, initial=0)
    expected_waste_percent = forms.DecimalField(label="Pierderi estimate %", min_value=0, max_value=Decimal("99.99"), max_digits=5, decimal_places=2, initial=0)
    target_margin_percent = forms.DecimalField(label="Marjă netă țintă %", min_value=0, max_value=Decimal("99.99"), max_digits=5, decimal_places=2, initial=20)
    fixed_costs = forms.DecimalField(label="Costuri fixe alocate perioadei (lei, fără TVA)", min_value=0, max_digits=14, decimal_places=2, required=False)
    expected_units = forms.IntegerField(label="Unități vândute estimate în perioadă", min_value=0, max_value=10**9, required=False)


class ScenarioProductForm(forms.Form):
    item = forms.ModelChoiceField(label="Produs din gestiune", queryset=InventoryItem.objects.none(), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item"].queryset = InventoryItem.objects.filter(active=True).select_related("product")
        self.fields["item"].label_from_instance = lambda item: str(item.product)


def simulator(request):
    product_form = ScenarioProductForm(request.GET)
    item = product_form.cleaned_data["item"] if product_form.is_valid() else None
    baseline = profitability_analysis(item) if item else None
    initial = {}
    if item:
        initial = {
            "cost_per_base_gross": baseline["cost_per_base_gross"],
            "retail_gross": item.retail_price_gross,
            "retail_unit_size": item.retail_unit_size,
            "purchase_vat_rate": item.purchase_vat_rate,
            "retail_vat_rate": item.retail_vat_rate,
            "expected_waste_percent": item.expected_waste_percent,
            "target_margin_percent": item.target_margin_percent,
        }
        if initial["cost_per_base_gross"] is not None:
            initial["cost_per_base_gross"] = initial["cost_per_base_gross"].quantize(Decimal("0.0001"))
    form = ScenarioForm(request.POST if request.method == "POST" else None, initial=initial)
    result = margin_scenario(**form.cleaned_data) if form.is_valid() else None
    return render(request, "comparator/profitability_simulator.html", {
        "product_form": product_form, "item": item, "baseline": baseline, "form": form, "result": result,
        "margin_change": (
            result["margin_amount_net"] - baseline["margin_amount_net"]
            if result and baseline and baseline["margin_amount_net"] is not None else None
        ),
    })
