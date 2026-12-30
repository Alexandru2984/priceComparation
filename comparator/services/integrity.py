from django.db.models import Count, F, Q
from django.db.models.functions import Round

from comparator.models import (
    Invoice,
    InvoiceLine,
    MetroOffer,
    Product,
    ProductCode,
    PurchaseReceipt,
    StockMovement,
    StocktakeLine,
    StocktakeSession,
    SupplierOffer,
)


def _check(name, severity, queryset, detail, example_field="pk"):
    count = queryset.count()
    return {
        "name": name,
        "severity": severity,
        "count": count,
        "detail": detail,
        "examples": [str(value)[:120] for value in queryset.values_list(example_field, flat=True)[:5]],
    }


def audit_data_integrity():
    """Find data states that can make price, matching, or stock results unreliable."""
    duplicate_eans = (
        Product.objects.exclude(ean="")
        .values("ean")
        .annotate(duplicates=Count("id"))
        .filter(duplicates__gt=1)
        .order_by("ean")
    )
    products_without_matching_ean_code = Product.objects.exclude(ean="").exclude(
        codes__kind=ProductCode.Kind.EAN,
        codes__code=F("ean"),
    )
    invalid_lines = InvoiceLine.objects.filter(
        Q(quantity__lte=0)
        | Q(units_per_package__lte=0)
        | Q(unit_size__lte=0)
        | Q(unit_price_gross__lt=0)
        | Q(vat_rate__lt=0)
        | Q(vat_rate__gt=100)
    )
    confirmed_unmatched_lines = InvoiceLine.objects.filter(
        needs_review=False,
        matched_product__isnull=True,
    )
    mismatched_document_units = InvoiceLine.objects.filter(needs_review=False, matched_product__isnull=False).exclude(
        base_unit=F("matched_product__base_unit")
    )
    invalid_offers = MetroOffer.objects.filter(Q(units_per_package__lte=0) | Q(unit_size__lte=0) | Q(price_gross__lt=0))
    zero_active_offers = MetroOffer.objects.filter(active=True, price_gross=0)
    mismatched_supplier_units = SupplierOffer.objects.exclude(base_unit=F("product__base_unit"))
    processed_documents_under_review = Invoice.objects.filter(
        status=Invoice.Status.PROCESSED,
        lines__needs_review=True,
    ).distinct()

    invalid_receipts = PurchaseReceipt.objects.filter(
        Q(order__canceled=True) | Q(order__sent_at__isnull=True)
        | ~Q(order__supplier_id=F("invoice__supplier_id"))
        | Q(invoice__receive_into_stock=False) | Q(invoice__document_type=Invoice.DocumentType.PRICE_LIST)
    )
    invalid_stocktakes = StocktakeLine.objects.filter(session__status=StocktakeSession.Status.COMPLETED).filter(
        Q(movement__isnull=True) & ~Q(counted_quantity=F("expected_quantity"))
        | Q(movement__isnull=False) & (
            ~Q(movement__inventory_item_id=F("item_id"))
            | ~Q(movement__reason=StockMovement.Reason.ADJUSTMENT)
            | ~Q(movement__quantity_delta=Round(F("counted_quantity") - F("expected_quantity"), precision=3))
        )
    )
    checks = [
        _check(
            "EAN duplicat în catalog",
            "ERROR",
            duplicate_eans,
            "Același cod nu trebuie să identifice mai multe produse.",
            "ean",
        ),
        _check(
            "EAN fără cod de catalog sincronizat",
            "WARN",
            products_without_matching_ean_code,
            "Câmpul EAN vechi și registrul de coduri trebuie să indice aceeași valoare.",
            "name",
        ),
        _check(
            "Linii de document cu valori imposibile",
            "ERROR",
            invalid_lines,
            "Cantitățile trebuie să fie pozitive, iar prețul și TVA-ul valide.",
            "original_name",
        ),
        _check(
            "Linii confirmate fără produs asociat",
            "ERROR",
            confirmed_unmatched_lines,
            "O linie fără asociere trebuie să rămână marcată pentru revizie.",
            "original_name",
        ),
        _check("Unități document incompatibile", "ERROR", mismatched_document_units,
               "Verifică unitatea liniei înainte de recepție sau comparație.", "original_name"),
        _check(
            "Oferte METRO cu valori imposibile",
            "ERROR",
            invalid_offers,
            "Ambalarea trebuie să fie pozitivă, iar prețul nu poate fi negativ.",
            "product__name",
        ),
        _check(
            "Oferte METRO active cu preț zero",
            "WARN",
            zero_active_offers,
            "Un preț zero activ poate denatura recomandările de cumpărare.",
            "product__name",
        ),
        _check(
            "Unități furnizor incompatibile",
            "ERROR",
            mismatched_supplier_units,
            "Oferta furnizorului trebuie normalizată în unitatea produsului.",
            "product__name",
        ),
        _check(
            "Documente procesate cu linii în revizie",
            "WARN",
            processed_documents_under_review,
            "Documentul trebuie trecut în starea de revizie până la confirmarea liniilor.",
            "pk",
        ),
        _check("Recepții de comandă neeligibile", "WARN", invalid_receipts,
               "Verifică asocierea cu documentul și furnizorul după modificări."),
        _check("Numărători aplicate fără ajustare corectă", "ERROR", invalid_stocktakes,
               "Ajustarea trebuie să corespundă produsului și diferenței inventarului fizic."),
    ]
    return {
        "checks": checks,
        "error_count": sum(check["count"] for check in checks if check["severity"] == "ERROR"),
        "warning_count": sum(check["count"] for check in checks if check["severity"] == "WARN"),
    }
