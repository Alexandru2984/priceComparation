from decimal import ROUND_CEILING, Decimal

from django import forms


class PublicComparisonForm(forms.Form):
    unit = forms.ChoiceField(label="Unitate", choices=(("KG", "Kilogram"), ("L", "Litru"), ("BUC", "Bucată")))
    quantity = forms.DecimalField(
        label="Cantitate necesară", min_value=Decimal("0.001"), max_value=100_000,
        max_digits=9, decimal_places=3,
    )
    size_a = forms.DecimalField(label="Cantitate per pachet A", min_value=Decimal("0.001"), max_value=100_000,
                                max_digits=9, decimal_places=3)
    price_a = forms.DecimalField(label="Preț pachet A (lei)", min_value=0, max_value=100_000,
                                 max_digits=9, decimal_places=2)
    size_b = forms.DecimalField(label="Cantitate per pachet B", min_value=Decimal("0.001"), max_value=100_000,
                                max_digits=9, decimal_places=3)
    price_b = forms.DecimalField(label="Preț pachet B (lei)", min_value=0, max_value=100_000,
                                 max_digits=9, decimal_places=2)

    def comparison(self):
        quantity = self.cleaned_data["quantity"]
        offers = []
        for option in ("a", "b"):
            size = self.cleaned_data[f"size_{option}"]
            price = self.cleaned_data[f"price_{option}"]
            packages = int((quantity / size).to_integral_value(rounding=ROUND_CEILING))
            offers.append({"packages": packages, "unit_price": price / size, "total": packages * price})
        return {
            "a": offers[0], "b": offers[1],
            "difference": abs(offers[0]["total"] - offers[1]["total"]),
            "winner": "A" if offers[0]["total"] < offers[1]["total"] else "B" if offers[1]["total"] < offers[0]["total"] else "",
        }
