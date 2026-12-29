from django.core.exceptions import ValidationError
from django.db import transaction

from comparator.models import Product, ProductCode

GTIN_LENGTHS = {8, 12, 13, 14}


def normalize_barcode(value):
    return "".join(str(int(character)) for character in str(value or "") if character.isdecimal())


def is_valid_gtin(value):
    code = normalize_barcode(value)
    if len(code) not in GTIN_LENGTHS:
        return False
    digits = [int(character) for character in code]
    check = digits.pop()
    weighted = sum(digit * (3 if index % 2 == 0 else 1) for index, digit in enumerate(reversed(digits)))
    return (10 - weighted % 10) % 10 == check


@transaction.atomic
def assign_ean(product, value):
    code = normalize_barcode(value)
    if not is_valid_gtin(code):
        raise ValidationError("Codul nu este un EAN/GTIN valid (8, 12, 13 sau 14 cifre).")
    locked_product = Product.objects.select_for_update().get(pk=product.pk)
    legacy_conflict = Product.objects.filter(ean=code).exclude(pk=product.pk).first()
    if legacy_conflict:
        raise ValidationError(f"Codul este deja asociat produsului «{legacy_conflict.name}».")
    code_record, _ = ProductCode.objects.get_or_create(
        kind=ProductCode.Kind.EAN,
        code=code,
        supplier=None,
        defaults={"product": product},
    )
    if code_record.product_id != product.pk:
        raise ValidationError(f"Codul este deja asociat produsului «{code_record.product.name}».")
    if locked_product.ean != code:
        locked_product.ean = code
        locked_product.save(update_fields=["ean"])
    product.ean = code
    return code
