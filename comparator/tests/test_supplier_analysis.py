from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from openpyxl import load_workbook

from comparator.models import ActivityLog, Invoice, InvoiceLine, MetroOffer, Product, Supplier
from comparator.services.supplier_analysis import supplier_analysis


class SupplierAnalysisTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.supplier = Supplier.objects.create(name="=Furnizor test")
        self.other = Supplier.objects.create(name="Alt furnizor")
        self.product = Product.objects.create(name="Lapte", base_unit="L")
        MetroOffer.objects.create(product=self.product, price_gross=4,
                                  valid_from=self.today - timedelta(days=20), active=False)
        MetroOffer.objects.create(product=self.product, price_gross=6, valid_from=self.today)
        MetroOffer.objects.create(product=self.product, price_gross=1, valid_from=self.today + timedelta(days=1))
        first = Invoice.objects.create(supplier=self.supplier, issued_at=self.today - timedelta(days=10),
                                       transport_gross=10)
        self.make_line(first, 10)
        InvoiceLine.objects.create(invoice=first, original_name="Neverificat", base_unit="L",
                                   quantity=1, unit_price_gross=10, needs_review=True)
        last = Invoice.objects.create(supplier=self.supplier, issued_at=self.today)
        self.make_line(last, 20)
        price_list = Invoice.objects.create(supplier=self.supplier, issued_at=self.today,
                                             document_type=Invoice.DocumentType.PRICE_LIST)
        self.make_line(price_list, 1000)
        other_invoice = Invoice.objects.create(supplier=self.other, issued_at=self.today)
        self.make_line(other_invoice, 5)

    def make_line(self, invoice, price):
        return InvoiceLine.objects.create(
            invoice=invoice, original_name="Lapte", base_unit="L", quantity=1,
            unit_price_gross=price, matched_product=self.product, needs_review=False,
        )

    def test_analysis_excludes_price_lists_and_uses_as_of_reference(self):
        analysis = supplier_analysis(self.today - timedelta(days=29), self.today, self.supplier)
        row = analysis["rows"][0]
        self.assertEqual(row["document_count"], 2)
        self.assertEqual(row["purchase_total"], Decimal("50"))
        self.assertEqual(row["verified_count"], 2)
        self.assertEqual(row["line_count"], 3)
        self.assertEqual(row["current_impact"], Decimal("23"))
        self.assertEqual(row["historical_impact"], Decimal("25"))
        product = analysis["products"][0]
        self.assertEqual(product["first_price"], Decimal("15"))
        self.assertEqual(product["last_price"], Decimal("20"))
        self.assertEqual(product["average_price"], Decimal("17.5"))
        self.assertEqual(product["quantity"], Decimal("2"))

    def test_private_report_and_formula_safe_export(self):
        self.assertEqual(self.client.get("/app/furnizori/analiza/").status_code, 302)
        self.client.force_login(get_user_model().objects.create_user("supplier-report", is_staff=True))
        response = self.client.get("/app/furnizori/analiza/", {"supplier": self.supplier.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["report"]["rows"]), 1)
        export = self.client.get("/app/furnizori/analiza/export/", {"supplier": self.supplier.pk})
        self.assertEqual(export.status_code, 200)
        workbook = load_workbook(BytesIO(export.content), read_only=True)
        self.assertEqual(workbook.sheetnames, ["Furnizori", "Produse"])
        self.assertEqual(workbook["Furnizori"]["A2"].value, "'=Furnizor test")
        workbook.close()
        self.assertTrue(ActivityLog.objects.filter(view_name="comparator:supplier_report_export").exists())
