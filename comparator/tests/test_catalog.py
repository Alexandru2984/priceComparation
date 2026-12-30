import io
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from openpyxl import load_workbook

from comparator.catalog import infer_category
from comparator.models import (
    MetroOffer,
    MetroOfferTier,
    MetroScrapedProduct,
    MetroScrapeJob,
    Product,
    ProductCode,
    ShoppingList,
    ShoppingListItem,
)
from comparator.services.barcodes import assign_ean, is_valid_gtin
from comparator.services.insights import current_source_options


class CategoryTests(TestCase):
    def test_infers_representative_categories(self):
        self.assertEqual(infer_category("Ciocolata cu lapte 100 g"), "Dulciuri")
        self.assertEqual(infer_category("Pasta de dinti mentol 75 ml"), "Igienă personală")
        self.assertEqual(infer_category("Detergent vase lamaie 1 L"), "Curățenie")
        self.assertEqual(infer_category("Salam uscat 500 g"), "Mezeluri")

    def test_categorize_command_uses_keywords_then_staging_fallback(self):
        job = MetroScrapeJob.objects.create(start_url="https://produse.metro.ro/shop")
        detergent = Product.objects.create(name="Detergent vase Mere 1 L", base_unit="L")
        unknown = Product.objects.create(name="Brand fără indicii 100 g", base_unit="KG")
        common = {
            "job": job,
            "product_url": "https://produse.metro.ro/shop/pv/test",
            "store_name": "METRO PUNCT TARGOVISTE",
            "units_per_package": 1,
            "unit_size": 1,
            "base_unit": "KG",
            "price_gross": Decimal("5.00"),
            "imported": True,
        }
        MetroScrapedProduct.objects.create(
            **common,
            external_id="D1",
            name=detergent.name,
            category="Fructe și legume",
            matched_product=detergent,
        )
        MetroScrapedProduct.objects.create(
            **common,
            external_id="U1",
            name=unknown.name,
            category="Snacks",
            matched_product=unknown,
        )
        call_command("categorize_products", "--overwrite")
        detergent.refresh_from_db()
        unknown.refresh_from_db()
        self.assertEqual(detergent.category, "Curățenie")
        self.assertEqual(unknown.category, "Snacks")


class CatalogExportTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            username="export-admin", password="A-test-password-2026!", is_staff=True
        )
        self.client.force_login(self.staff)
        self.product = Product.objects.create(
            name="Chipsuri test 100 g", category="Snacks", base_unit="KG"
        )
        offer = MetroOffer.objects.create(
            product=self.product,
            units_per_package=1,
            unit_size=Decimal("0.1"),
            price_gross=Decimal("5.50"),
            valid_from=date(2026, 7, 15),
            source="Selenium METRO PUNCT TARGOVISTE",
        )
        MetroOfferTier.objects.create(
            offer=offer,
            min_packages=4,
            price_gross=Decimal("4.80"),
        )

    def test_catalog_can_be_filtered_by_category(self):
        Product.objects.create(name="Lapte ascuns 1 L", category="Lactate", base_unit="L")
        response = self.client.get("/app/catalog/?category=Snacks")
        self.assertContains(response, "Chipsuri test")
        self.assertNotContains(response, "Lapte ascuns")

    def test_excel_export_contains_catalog_and_offer_history(self):
        response = self.client.get("/app/catalog/export/xlsx/?category=Snacks")
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(io.BytesIO(response.content), read_only=True)
        self.assertEqual(workbook.sheetnames, ["Catalog curent", "Toate ofertele"])
        self.assertEqual(workbook["Catalog curent"]["A2"].value, "Chipsuri test 100 g")
        self.assertEqual(workbook["Catalog curent"]["D2"].value, "Snacks")
        self.assertIn("4+ pachete", workbook["Catalog curent"]["J2"].value)

    def test_csv_export_is_excel_compatible(self):
        response = self.client.get("/app/catalog/export/csv/?category=Snacks")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))
        self.assertIn("Chipsuri test 100 g".encode(), response.content)
        self.assertIn(b";", response.content)
        self.assertIn(b"4+ pachete", response.content)

    def test_csv_and_excel_neutralize_formula_prefixes(self):
        dangerous = Product.objects.create(name="\t=SUM(1,1)", base_unit="BUC")

        csv_response = self.client.get("/app/catalog/export/csv/")
        xlsx_response = self.client.get("/app/catalog/export/xlsx/")
        workbook = load_workbook(io.BytesIO(xlsx_response.content), read_only=True, data_only=False)
        rows = list(workbook["Catalog curent"].iter_rows(values_only=True))
        exported = next(row[0] for row in rows if "SUM(1,1)" in str(row[0]))

        self.assertIn(b"\t\t=SUM(1,1)", csv_response.content)
        self.assertEqual(exported, "'\t=SUM(1,1)")
        dangerous.delete()


class BarcodeIntegrityTests(TestCase):
    def test_legacy_ean_owner_cannot_be_overwritten(self):
        owner = Product.objects.create(name="Proprietar EAN", ean="4006381333931", base_unit="BUC")
        other = Product.objects.create(name="Alt produs", base_unit="BUC")
        with self.assertRaises(ValidationError):
            assign_ean(other, owner.ean)
        self.assertFalse(ProductCode.objects.filter(product=other).exists())

    def test_unicode_digit_input_does_not_raise(self):
        self.assertFalse(is_valid_gtin("²" * 13))

    def test_existing_alias_cannot_be_stolen_by_new_product_form(self):
        owner = Product.objects.create(name="Proprietar alias", base_unit="BUC")
        ProductCode.objects.create(product=owner, kind=ProductCode.Kind.EAN, code="4006381333931")
        self.client.force_login(get_user_model().objects.create_superuser("catalog-owner", password="test-pass"))
        response = self.client.post("/app/catalog/adauga/", {
            "name": "Produs nou", "base_unit": "BUC", "ean": "4006381333931", "active": "on",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Product.objects.filter(name="Produs nou").exists())
        self.assertEqual(ProductCode.objects.get(code="4006381333931").product, owner)


class PurchaseQuoteTests(TestCase):
    def test_quote_uses_cheapest_whole_packages_and_ignores_future_prices(self):
        product = Product.objects.create(name="Apă bax", base_unit="L")
        today = timezone.localdate()
        MetroOffer.objects.create(product=product, unit_size=10, price_gross=12, valid_from=today)
        MetroOffer.objects.create(product=product, unit_size=1, price_gross=2, valid_from=today)
        MetroOffer.objects.create(product=product, unit_size=1, price_gross=1, valid_from=today + timedelta(days=1))
        quote = current_source_options(product, Decimal("3"))[0]
        self.assertEqual(quote["total"], Decimal("6"))
        self.assertEqual(quote["package_count"], 3)
        self.assertEqual(product.current_metro_offer().price_gross, Decimal("12"))

    def test_staff_can_quote_and_add_quantity_to_open_shopping_list(self):
        self.client.force_login(get_user_model().objects.create_user("quote-operator", is_staff=True))
        product = Product.objects.create(name="Produs ofertă", base_unit="L")
        MetroOffer.objects.create(product=product, unit_size=2, price_gross=4, valid_from=timezone.localdate())
        shopping_list = ShoppingList.objects.create(name="Listă nouă")
        response = self.client.get(f"/app/catalog/{product.pk}/?quantity=5")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["quote_best"]["total"], Decimal("12"))
        response = self.client.post(f"/app/catalog/{product.pk}/", {
            "quantity": "5", "shopping_list": shopping_list.pk,
        })
        self.assertRedirects(response, f"/app/cumparaturi/{shopping_list.pk}/")
        self.assertEqual(ShoppingListItem.objects.get().quantity, Decimal("5"))
        self.client.post(f"/app/catalog/{product.pk}/", {"quantity": "7", "shopping_list": shopping_list.pk})
        self.assertEqual(ShoppingListItem.objects.get().quantity, Decimal("5"))

    def test_quote_rejects_bad_quantity_and_archived_list(self):
        self.client.force_login(get_user_model().objects.create_user("quote-staff", is_staff=True))
        product = Product.objects.create(name="Produs ofertă", base_unit="BUC")
        shopping_list = ShoppingList.objects.create(name="Arhivată", archived=True)
        response = self.client.get(f"/app/catalog/{product.pk}/?quantity=-1")
        self.assertTrue(response.context["quote_form"].errors)
        response = self.client.post(f"/app/catalog/{product.pk}/", {
            "quantity": "1", "shopping_list": shopping_list.pk,
        })
        self.assertTrue(response.context["quote_add_form"].errors)
        self.assertFalse(ShoppingListItem.objects.exists())
