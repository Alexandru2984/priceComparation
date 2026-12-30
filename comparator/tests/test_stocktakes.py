from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from comparator.models import InventoryItem, Product, StockMovement, StocktakeSession
from comparator.services.inventory import allocate_inventory_lot, record_stock_movement
from comparator.services.stocktakes import apply_stocktake, save_stocktake_count


class StocktakeTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username="stocktake-admin")
        self.operator = get_user_model().objects.create_user(username="stocktake-operator", is_staff=True)
        self.product = Product.objects.create(name="Cafea", base_unit="BUC", ean="4006381333931")
        self.item = InventoryItem.objects.create(product=self.product)
        self.session = StocktakeSession.objects.create(name="Numărătoare")
        self.movement(10)

    def movement(self, quantity):
        return record_stock_movement(self.item, delta=Decimal(quantity), reason=StockMovement.Reason.ADJUSTMENT, note="Test")

    def test_apply_is_idempotent_and_uses_ledger(self):
        line = save_stocktake_count(self.session, self.item, Decimal("8"), Decimal("10"))
        apply_stocktake(self.session, self.admin)
        line.refresh_from_db()
        self.assertEqual(line.movement.quantity_delta, Decimal("-2"))
        self.assertEqual(self.item.current_quantity, Decimal("8"))
        with self.assertRaises(ValidationError):
            apply_stocktake(self.session, self.admin)
        self.assertEqual(StockMovement.objects.count(), 2)

    def test_changed_balance_requires_recount_and_lots_are_preserved(self):
        save_stocktake_count(self.session, self.item, Decimal("5"), Decimal("10"))
        self.movement(2)
        with self.assertRaises(ValidationError):
            apply_stocktake(self.session, self.admin)
        self.assertEqual(self.item.current_quantity, Decimal("12"))
        save_stocktake_count(self.session, self.item, Decimal("5"), Decimal("12"))
        allocate_inventory_lot(self.item, code="LOT", expires_on=timezone.localdate() + timedelta(days=5), quantity=8)
        with self.assertRaises(ValidationError):
            apply_stocktake(self.session, self.admin)
        self.assertEqual(self.item.current_quantity, Decimal("12"))
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, StocktakeSession.Status.OPEN)

    def test_operator_scans_and_counts_but_admin_applies(self):
        self.client.force_login(self.operator)
        detail = f"/app/stoc/inventare/{self.session.pk}/"
        page = self.client.get(detail, {"q": self.product.ean})
        self.assertContains(page, self.product.name)
        self.assertIn("camera=(self)", page["Permissions-Policy"])
        self.assertIn("camera=()", self.client.get("/app/stoc/")["Permissions-Policy"])
        response = self.client.get(detail, {"product": self.product.pk})
        self.assertEqual(response.status_code, 302)
        count_url = response["Location"]
        count_page = self.client.get(count_url)
        snapshot = count_page.context["form"].initial["snapshot"]
        self.assertEqual(self.client.post(count_url, {"counted": "9", "snapshot": snapshot}).status_code, 302)
        self.assertEqual(self.client.post(f"{detail}inchide/", {"action": "apply"}).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(f"{detail}inchide/", {"action": "apply"}).status_code, 302)
        self.assertEqual(self.item.current_quantity, Decimal("9"))
