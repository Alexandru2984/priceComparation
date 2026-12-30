from django import forms
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe

from .models import Supplier
from .services.commercial import commercial_report, commercial_xlsx


class CommercialFilter(forms.Form):
    months = forms.TypedChoiceField(label="Perioadă", choices=[(3, "3 luni"), (6, "6 luni"), (12, "12 luni")], coerce=int, initial=6)
    supplier = forms.ModelChoiceField(label="Furnizor", queryset=Supplier.objects.none(), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["supplier"].queryset = Supplier.objects.order_by("name")


@require_safe
def commercial(request, export=False):
    data = request.GET.copy()
    data.setdefault("months", "6")
    form = CommercialFilter(data)
    if not form.is_valid():
        return render(request, "comparator/commercial_report.html", {"form": form}, status=400)
    report = commercial_report(form.cleaned_data["months"], form.cleaned_data["supplier"])
    if export:
        response = HttpResponse(commercial_xlsx(report), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"] = f'attachment; filename="analiza-comerciala-{report["end"].isoformat()}.xlsx"'
        return response
    query = request.GET.copy()
    query.pop("page", None)
    page = Paginator(report["categories"], 40).get_page(request.GET.get("page"))
    return render(request, "comparator/commercial_report.html", {
        "form": form, "report": report, "page_obj": page, "page_query": query.urlencode(),
    })
