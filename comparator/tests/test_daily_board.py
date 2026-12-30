from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from comparator.models import InventoryItem, Invoice, InvoiceLine, Product, PurchaseOrder, PurchaseOrderLine, Supplier
from comparator.services.invoices import unreconciled_invoices


class DailyBoardTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="daily-owner", is_staff=True)
        self.supplier = Supplier.objects.create(name="Furnizor zilnic")
        self.product = Product.objects.create(name="Produs zilnic", base_unit="BUC")
        self.inventory = InventoryItem.objects.create(product=self.product, minimum_quantity=2, target_quantity=5)

    def test_exact_reconciliation_filter_matches_document_model(self):
        for number, total, expected in (("T1", "10.05", False), ("T2", "10.06", True), ("T3", "12", True)):
            invoice = Invoice.objects.create(
                supplier=self.supplier, number=number, issued_at=timezone.localdate(),
                document_total_gross=Decimal(total),
            )
            InvoiceLine.objects.create(invoice=invoice, original_name="Marfă", quantity=1, unit_price_gross=10)
            self.assertEqual(not invoice.is_reconciled, expected)
        self.assertEqual(set(unreconciled_invoices(Invoice.objects.all()).values_list("number", flat=True)), {"T2", "T3"})
        self.client.force_login(self.user)
        response = self.client.get("/app/facturi/", {"reconciliation": "unbalanced"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].paginator.count, 2)

    def test_board_uses_outstanding_orders_and_private_actions(self):
        path = "/app/azi/"
        self.assertEqual(self.client.get(path).status_code, 302)
        self.client.force_login(self.user)
        response = self.client.get(path)
        self.assertContains(response, "De reaprovizionat")
        order = PurchaseOrder.objects.create(
            supplier=self.supplier, sent_at=timezone.now(), expected_on=timezone.localdate() - timedelta(days=1),
        )
        PurchaseOrderLine.objects.create(order=order, product=self.product, quantity=5)
        invoice = Invoice.objects.create(
            supplier=self.supplier, issued_at=timezone.localdate(), status=Invoice.Status.ERROR,
            document_total_gross=100,
        )
        response = self.client.get(path)
        self.assertContains(response, "Comenzi întârziate")
        self.assertContains(response, "Documente cu eroare OCR")
        self.assertContains(response, "Totaluri de reconciliat")
        self.assertContains(response, "Necesar acoperit de comenzi trimise")
        self.assertNotContains(response, "De reaprovizionat")
        self.assertContains(response, f"/app/facturi/{invoice.pk}/")
        self.assertContains(self.client.get("/app/comenzi/", {"status": "overdue"}), str(order))
