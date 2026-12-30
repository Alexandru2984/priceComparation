from datetime import datetime, time, timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from openpyxl import load_workbook

from comparator.models import Invoice, InvoiceLine, Product, PurchaseOrder, PurchaseOrderLine, Supplier
from comparator.services.commercial import commercial_report, commercial_xlsx, shift_month
from comparator.services.inventory import sync_stock_from_line
from comparator.services.purchases import link_receipt


class CommercialTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.previous = shift_month(self.today, -1)
        self.supplier = Supplier.objects.create(name="=Furnizor")
        self.product = Product.objects.create(name="Lapte", base_unit="L")
        self.other = Product.objects.create(name="Apă", base_unit="L")

    def invoice(self, day, price, quantity, product, **kwargs):
        invoice = Invoice.objects.create(supplier=self.supplier, issued_at=day, **kwargs)
        line = InvoiceLine.objects.create(
            invoice=invoice, matched_product=product, original_name=product.name, base_unit=product.base_unit,
            quantity=quantity, unit_price_gross=price, needs_review=False,
        )
        return invoice, line

    def test_comparable_basket_and_document_totals(self):
        self.invoice(self.previous, 10, 2, self.product, document_total_gross=Decimal("21"))
        self.invoice(self.previous, 30, 1, self.other)
        self.invoice(self.today, 12, 10, self.product)
        self.invoice(self.today, 1000, 1, self.product, document_type=Invoice.DocumentType.PRICE_LIST)
        report = commercial_report(3)
        self.assertEqual(report["total"], Decimal("171"))
        self.assertEqual(report["document_count"], 3)
        self.assertEqual(report["unreconciled_count"], 1)
        latest = report["categories"][-1]
        self.assertEqual(latest["comparable"], 1)
        self.assertEqual(latest["cost_change_percent"], Decimal("20"))
        workbook = load_workbook(BytesIO(commercial_xlsx(report)), read_only=True)
        self.assertEqual(workbook["Achiziții furnizori"]["B2"].data_type, "s")
        self.assertEqual(workbook["Achiziții furnizori"]["B2"].value, "'=Furnizor")
        workbook.close()

    def test_supplier_completion_and_lead_time_from_receipts(self):
        order = PurchaseOrder.objects.create(
            supplier=self.supplier,
            sent_at=timezone.make_aware(datetime.combine(self.today - timedelta(days=2), time(12))),
            expected_on=self.today,
        )
        PurchaseOrderLine.objects.create(order=order, product=self.product, quantity=5)
        invoice, line = self.invoice(self.today, 12, 2, self.product, receive_into_stock=True)
        sync_stock_from_line(line)
        link_receipt(order, invoice, self.today - timedelta(days=1))
        self.assertEqual(commercial_report(3)["deliveries"][0]["partial"], 1)
        invoice, line = self.invoice(self.today, 12, 3, self.product, receive_into_stock=True)
        sync_stock_from_line(line)
        link_receipt(order, invoice, self.today)
        row = commercial_report(3)["deliveries"][0]
        self.assertEqual(row["completed"], 1)
        self.assertEqual(row["average_lead_days"], 2)
        self.assertEqual(row["on_time_percent"], 100)
        self.assertEqual(row["fulfilment_percent"], 100)

    def test_private_report_and_export(self):
        path = "/app/rapoarte/comercial/"
        self.assertEqual(self.client.get(path).status_code, 302)
        self.client.force_login(get_user_model().objects.create_user(username="commercial", is_staff=True))
        self.assertContains(self.client.get(path), "Achiziții lunare")
        self.assertEqual(self.client.get(path, {"months": "1000"}).status_code, 400)
        self.assertEqual(self.client.get(f"{path}export/").status_code, 200)
