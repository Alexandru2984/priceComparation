from django.contrib.auth import get_user_model
from django.test import TestCase

from comparator.models import Product, ShoppingList, ShoppingListItem


class ShoppingListLifecycleTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("shopping-staff", is_staff=True))
        self.shopping_list = ShoppingList.objects.create(name="Comandă", budget_gross=100)
        self.product = Product.objects.create(name="Lapte", base_unit="L")
        self.item = ShoppingListItem.objects.create(
            shopping_list=self.shopping_list, product=self.product, quantity=3, purchased=True,
            priority=ShoppingListItem.Priority.HIGH,
        )

    def test_archive_and_reopen_enforce_read_only_state(self):
        url = f"/app/cumparaturi/{self.shopping_list.pk}/arhiva/"
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url, {"state": "archived"})
        self.shopping_list.refresh_from_db()
        self.assertTrue(self.shopping_list.archived)
        self.assertNotContains(self.client.get("/app/cumparaturi/"), "Comandă")
        self.assertContains(self.client.get("/app/cumparaturi/?status=archived"), "Comandă")
        self.assertEqual(self.client.post(f"/app/cumparaturi/articol/{self.item.pk}/sterge/").status_code, 403)
        self.assertTrue(ShoppingListItem.objects.filter(pk=self.item.pk).exists())
        self.client.post(url, {"state": "open"})
        self.shopping_list.refresh_from_db()
        self.assertFalse(self.shopping_list.archived)

    def test_duplicate_preserves_quantities_and_resets_purchased_state(self):
        response = self.client.post(f"/app/cumparaturi/{self.shopping_list.pk}/copiaza/")
        duplicate = ShoppingList.objects.exclude(pk=self.shopping_list.pk).get()
        self.assertRedirects(response, f"/app/cumparaturi/{duplicate.pk}/")
        self.assertEqual(duplicate.budget_gross, 100)
        item = duplicate.items.get()
        self.assertEqual(item.quantity, 3)
        self.assertEqual(item.priority, ShoppingListItem.Priority.HIGH)
        self.assertFalse(item.purchased)
