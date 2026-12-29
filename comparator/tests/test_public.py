from decimal import Decimal

from django.test import TestCase


class PublicCalculatorTests(TestCase):
    def test_example_compares_whole_packages(self):
        response = self.client.get("/")
        result = response.context["public_comparison"]
        self.assertEqual(result["a"]["packages"], 2)
        self.assertEqual(result["b"]["packages"], 5)
        self.assertEqual(result["difference"], Decimal("7.80"))
        self.assertEqual(result["winner"], "B")

    def test_custom_values_and_equal_cost(self):
        response = self.client.get("/", {
            "unit": "KG", "quantity": "10", "size_a": "5", "price_a": "10",
            "size_b": "2", "price_b": "4",
        })
        result = response.context["public_comparison"]
        self.assertEqual(result["a"]["total"], Decimal("20"))
        self.assertEqual(result["difference"], Decimal("0"))
        self.assertEqual(result["winner"], "")

    def test_invalid_quantity_is_reported_without_calculation(self):
        response = self.client.get("/", {
            "unit": "L", "quantity": "3", "size_a": "0", "price_a": "10",
            "size_b": "2", "price_b": "4",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["public_comparison"])
        self.assertIn("size_a", response.context["comparison_form"].errors)
