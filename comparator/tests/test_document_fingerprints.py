import io
from datetime import date
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from PIL import Image

from comparator.models import DocumentPage, Invoice, Supplier


class DocumentFingerprintTests(TestCase):
    def test_duplicate_upload_requires_explicit_confirmation_and_links_original(self):
        user = get_user_model().objects.create_user(username="fingerprint", is_staff=True)
        self.client.force_login(user)
        supplier = Supplier.objects.create(name="Furnizor hash")
        content = io.BytesIO()
        Image.new("RGB", (40, 40), "white").save(content, format="JPEG")

        def upload(number, allow=False):
            return self.client.post("/app/facturi/adauga/", {
                "supplier": supplier.pk, "document_type": "INVOICE", "number": number,
                "issued_at": date.today().isoformat(),
                "documents": SimpleUploadedFile(f"{number}.jpg", content.getvalue(), content_type="image/jpeg"),
                "allow_duplicate": "on" if allow else "",
            })

        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            self.assertEqual(upload("first").status_code, 302)
            first = Invoice.objects.get(number="first")
            DocumentPage.objects.filter(invoice=first).update(content_sha256="")
            call_command("index_document_files", verbosity=0)
            self.assertContains(upload("second"), "Fișierele există pe documentele")
            self.assertEqual(Invoice.objects.count(), 1)
            self.assertEqual(upload("second", True).status_code, 302)
            second = Invoice.objects.get(number="second")
            self.assertContains(self.client.get(f"/app/facturi/{second.pk}/"), "Fișiere identice în alte documente")
