from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from comparator.models import Invoice, InvoiceLine, Product, ShoppingList, ShoppingListItem, StockMovement, Supplier
from comparator.services.inventory import sync_stock_from_line
from comparator.services.purchases import create_purchase_order, link_receipt, order_progress


class PurchaseTests(TestCase):
    def setUp(self):
        self.supplier = Supplier.objects.create(name="Furnizor")
        self.product = Product.objects.create(name="Lapte", base_unit="L")
        self.shopping_list = ShoppingList.objects.create(name="Necesar")
        self.item = ShoppingListItem.objects.create(shopping_list=self.shopping_list, product=self.product, quantity=10)
        self.order = create_purchase_order(self.shopping_list, self.supplier, [self.item.pk])
        self.order.sent_at = timezone.now()
        self.order.save(update_fields=["sent_at"])

    def receipt(self, quantity):
        invoice = Invoice.objects.create(supplier=self.supplier, issued_at=date.today(), receive_into_stock=True)
        line = InvoiceLine.objects.create(
            invoice=invoice, original_name="Lapte", quantity=quantity, base_unit="L",
            unit_price_gross=4, matched_product=self.product, needs_review=False,
        )
        sync_stock_from_line(line)
        link_receipt(self.order, invoice, timezone.localdate())
        return invoice, line

    def test_partial_and_over_delivery_use_existing_ledger(self):
        invoice, line = self.receipt(4)
        self.assertEqual(order_progress(self.order)["status"], "Parțială")
        with self.assertRaises(ValidationError):
            link_receipt(self.order, invoice, timezone.localdate())
        self.receipt(7)
        progress = order_progress(self.order)
        self.assertEqual(progress["status"], "Recepționată")
        self.assertEqual(progress["rows"][0]["difference"], Decimal("1"))
        self.assertEqual(StockMovement.objects.count(), 2)
        line.needs_review = True
        line.save()
        sync_stock_from_line(line)
        self.assertEqual(order_progress(self.order)["status"], "Parțială")

    def test_cannot_order_same_list_quantity_twice(self):
        with self.assertRaises(ValidationError):
            create_purchase_order(self.shopping_list, self.supplier, [self.item.pk])

    def test_order_pages_are_private_and_action_requires_post(self):
        url = f"/app/comenzi/{self.order.pk}/"
        self.assertEqual(self.client.get(url).status_code, 302)
        user = get_user_model().objects.create_user(username="order-operator", is_staff=True)
        self.client.force_login(user)
        self.assertContains(self.client.get(url), "Trimisă")
        self.assertContains(self.client.get("/app/comenzi/"), "Comenzi furnizori")
        self.assertEqual(self.client.get(f"{url}actiune/").status_code, 405)

    def test_sent_order_reduces_replenishment_and_exports(self):
        from io import BytesIO

        from openpyxl import load_workbook

        from comparator.models import InventoryItem
        from comparator.services.inventory import create_replenishment_list

        InventoryItem.objects.create(product=self.product, minimum_quantity=2, target_quantity=12)
        replenishment = create_replenishment_list()
        self.assertEqual(replenishment.items.get().quantity, Decimal("2"))
        self.client.force_login(get_user_model().objects.create_user(username="order-export", is_staff=True))
        response = self.client.get(f"/app/comenzi/{self.order.pk}/export/")
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        self.assertEqual(workbook["Produse"]["C2"].value, 10)
        workbook.close()
