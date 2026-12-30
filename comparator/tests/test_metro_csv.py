from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from comparator.models import MetroOffer, Product


class MetroCsvValidationTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("metro-csv-owner", password="test-pass"))

    def test_invalid_price_rolls_back_whole_import(self):
        upload = SimpleUploadedFile("preturi.csv", b"name,base_unit,price_gross\nValid,BUC,12.00\nInvalid,BUC,NaN\n")
        response = self.client.post("/app/metro/importa/", {"file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Linia 3")
        self.assertFalse(MetroOffer.objects.exists())
        self.assertFalse(Product.objects.exists())

    def test_missing_price_does_not_create_zero_price(self):
        upload = SimpleUploadedFile("preturi.csv", b"name,base_unit,price_gross\nProdus,BUC,\n")
        response = self.client.post("/app/metro/importa/", {"file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MetroOffer.objects.exists())
