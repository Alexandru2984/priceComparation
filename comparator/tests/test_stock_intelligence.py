from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from threading import Barrier

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from openpyxl import load_workbook

from comparator.models import InventoryItem, InventoryLot, Product, StockMovement
from comparator.services.exports import build_complete_data_xlsx
from comparator.services.inventory import (
    allocate_inventory_lot,
    create_replenishment_list,
    inventory_intelligence,
    inventory_with_balance,
    record_stock_count,
    record_stock_movement,
    release_inventory_lot,
)


class StockIntelligenceTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.item = InventoryItem.objects.create(
            product=Product.objects.create(name="Lapte", base_unit="L"),
            minimum_quantity=2, target_quantity=10, lead_time_days=4, safety_stock_days=2,
        )
        self.admin = get_user_model().objects.create_superuser("stock-owner")
        self.operator = get_user_model().objects.create_user("stock-operator", is_staff=True)
        record_stock_movement(self.item, delta=Decimal("20"), reason=StockMovement.Reason.OPENING, note="Inițial")

    def snapshot(self):
        return inventory_intelligence(inventory_with_balance(InventoryItem.objects.filter(pk=self.item.pk)), 30)[0]

    def test_batch_allocates_existing_stock_and_decrements_with_sale(self):
        lot = allocate_inventory_lot(self.item, code="A1", expires_on=self.today, quantity=Decimal("12"))
        self.assertEqual(self.item.current_quantity, Decimal("20"))
        self.assertEqual(self.snapshot()["expiring"], Decimal("12"))
        with self.assertRaises(ValidationError):
            allocate_inventory_lot(self.item, code="A2", expires_on=self.today, quantity=Decimal("9"))
        with self.assertRaises(ValidationError):
            record_stock_movement(self.item, delta=Decimal("-9"), reason=StockMovement.Reason.SALE, note="")
        record_stock_movement(self.item, delta=Decimal("-3"), reason=StockMovement.Reason.SALE, note="", lot_id=lot.pk)
        lot.refresh_from_db()
        self.assertEqual(lot.remaining_quantity, Decimal("9"))
        self.assertEqual(self.item.current_quantity, Decimal("17"))
        self.assertEqual(self.snapshot()["sold"], Decimal("3"))
        self.assertTrue(release_inventory_lot(lot))
        self.assertFalse(release_inventory_lot(lot))
        self.assertEqual(self.item.current_quantity, Decimal("17"))
        self.assertEqual(self.snapshot()["allocated"], Decimal("0"))

    def test_expired_quantity_and_recorded_sales_influence_reordering(self):
        record_stock_movement(self.item, delta=Decimal("-12"), reason=StockMovement.Reason.SALE, note="")
        allocate_inventory_lot(self.item, code="EXPIRED", expires_on=self.today - timedelta(days=1), quantity=Decimal("7"))
        row = self.snapshot()
        self.assertEqual(row["expired"], Decimal("7"))
        self.assertEqual(row["sellable"], Decimal("1"))
        self.assertEqual(row["daily_sales"], Decimal("0.4"))
        self.assertEqual(row["reorder_point"], Decimal("2.400"))
        self.assertEqual(row["required"], Decimal("9"))
        self.assertEqual(create_replenishment_list().items.get().quantity, Decimal("9"))

    def test_physical_count_and_allocation_conflict(self):
        lot = allocate_inventory_lot(self.item, code="A1", expires_on=self.today, quantity=Decimal("12"))
        with self.assertRaises(ValidationError):
            record_stock_count(self.item, counted_quantity=Decimal("10"), note="Numărat")
        release_inventory_lot(lot)
        movement = record_stock_count(self.item, counted_quantity=Decimal("10"), note="Numărat")
        self.assertEqual(movement.quantity_delta, Decimal("-10"))
        self.assertEqual(self.item.current_quantity, Decimal("10"))
        self.assertIsNone(record_stock_count(self.item, counted_quantity=Decimal("10"), note="Numărat"))

    def test_lot_from_another_item_and_read_only_roles(self):
        other = InventoryItem.objects.create(product=Product.objects.create(name="Apă", base_unit="L"))
        record_stock_movement(other, delta=Decimal("4"), reason=StockMovement.Reason.OPENING, note="")
        lot = allocate_inventory_lot(other, code="X", expires_on=self.today, quantity=Decimal("2"))
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(f"/app/stoc/{self.item.pk}/").status_code, 200)
        self.assertEqual(self.client.post(f"/app/stoc/{self.item.pk}/loturi/adauga/", {}).status_code, 403)
        self.client.force_login(self.admin)
        response = self.client.post(f"/app/stoc/{self.item.pk}/miscare/", {
            "quantity_delta": "-1", "reason": "SALE", "lot": lot.pk, "note": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.item.current_quantity, Decimal("20"))
        self.assertEqual(StockMovement.objects.filter(lot=lot).count(), 0)

    def test_admin_can_allocate_lot_and_record_count_using_forms(self):
        self.client.force_login(self.admin)
        response = self.client.post(f"/app/stoc/{self.item.pk}/loturi/adauga/", {
            "lot-code": "AB", "lot-expires_on": self.today.isoformat(), "lot-assigned_quantity": "5",
        })
        self.assertRedirects(response, f"/app/stoc/{self.item.pk}/")
        self.assertEqual(InventoryLot.objects.get().assigned_quantity, Decimal("5"))
        response = self.client.post(f"/app/stoc/{self.item.pk}/inventar-fizic/", {
            "count-counted_quantity": "17", "count-note": "Numărătoare",
        })
        self.assertRedirects(response, f"/app/stoc/{self.item.pk}/")
        self.assertEqual(self.item.current_quantity, Decimal("17"))


    def test_complete_export_contains_batch_balance_and_reorder_policy(self):
        allocate_inventory_lot(self.item, code="=FORMULA", expires_on=self.today, quantity=Decimal("3"))
        workbook = load_workbook(BytesIO(build_complete_data_xlsx()), read_only=True)
        self.assertEqual(workbook["Loturi stoc"]["C2"].value, "'=FORMULA")
        self.assertEqual(workbook["Loturi stoc"]["G2"].value, 3)
        self.assertEqual(workbook["Inventar"]["P2"].value, 4)
        self.assertEqual(workbook["Inventar"]["Q2"].value, 2)
        workbook.close()


class ConcurrentLotAllocationTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_allocations_cannot_overcommit_existing_stock(self):
        item = InventoryItem.objects.create(product=Product.objects.create(name="Lot concurent", base_unit="BUC"))
        record_stock_movement(item, delta=Decimal("10"), reason=StockMovement.Reason.OPENING, note="")
        start = Barrier(2)

        def allocate(code):
            try:
                local_item = InventoryItem.objects.get(pk=item.pk)
                start.wait(timeout=10)
                allocate_inventory_lot(local_item, code=code, expires_on=timezone.localdate(), quantity=Decimal("7"))
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(allocate, ["A", "B"]))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(InventoryLot.objects.filter(inventory_item=item).count(), 1)
        self.assertEqual(item.current_quantity, Decimal("10"))
