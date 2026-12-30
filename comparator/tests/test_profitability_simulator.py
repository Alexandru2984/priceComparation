from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from comparator.services.insights import margin_scenario


class ProfitabilitySimulatorTests(TestCase):
    def inputs(self):
        return {
            "cost_per_base_gross": Decimal("12"), "retail_gross": Decimal("24"),
            "retail_unit_size": Decimal("1"), "purchase_vat_rate": Decimal("20"),
            "retail_vat_rate": Decimal("20"), "expected_waste_percent": Decimal("20"),
            "target_margin_percent": Decimal("40"), "fixed_costs": Decimal("100"),
            "expected_units": 20,
        }

    def test_vat_waste_and_break_even(self):
        result = margin_scenario(**self.inputs())
        self.assertEqual(result["effective_cost_net"], Decimal("12.5"))
        self.assertEqual(result["waste_cost_net"], Decimal("2.5"))
        self.assertEqual(result["margin_amount_net"], Decimal("7.5"))
        self.assertEqual(result["break_even_units"], 14)
        self.assertEqual(result["period_result"], Decimal("50"))
        self.assertEqual(result["recommended_retail_gross"], Decimal("25.00"))
        loss = margin_scenario(**{**self.inputs(), "retail_gross": Decimal("0")})
        self.assertIsNone(loss["break_even_units"])
        self.assertEqual(loss["status"], "LOSS")

    def test_form_validates_percentages_and_renders_result(self):
        path = "/app/marje/simulator/"
        self.assertEqual(self.client.get(path).status_code, 302)
        self.client.force_login(get_user_model().objects.create_user(username="simulator", is_staff=True))
        self.assertContains(self.client.post(path, self.inputs()), "14")
        response = self.client.post(path, {**self.inputs(), "expected_waste_percent": "100"})
        self.assertTrue(response.context["form"].errors)
        self.assertIsNone(response.context["result"])
