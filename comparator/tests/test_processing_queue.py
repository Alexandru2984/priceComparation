from datetime import date

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings

from comparator.models import DocumentProcessingJob, Invoice, Supplier
from comparator.services.processing_queue import enqueue_document


class DocumentProcessingQueueTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            username="queue-admin",
            password="A-test-password-2026!",
            is_staff=True,
        )
        self.supplier = Supplier.objects.create(name="Furnizor coadă")

    @override_settings(OLLAMA_ENABLED=False)
    def test_worker_processes_pasted_text_from_database_queue(self):
        invoice = Invoice.objects.create(
            supplier=self.supplier,
            issued_at=date(2026, 8, 26),
            ocr_text="Coca Cola 2L - 2 bucati x 7,90 RON",
        )
        job, created = enqueue_document(invoice, requested_by=self.staff)
        duplicate, duplicate_created = enqueue_document(invoice, requested_by=self.staff, force_ocr=False)

        self.assertTrue(created)
        self.assertFalse(duplicate_created)
        self.assertEqual(duplicate, job)
        call_command("process_document_queue", once=True, verbosity=0)

        job.refresh_from_db()
        invoice.refresh_from_db()
        self.assertEqual(job.status, DocumentProcessingJob.Status.COMPLETED)
        self.assertEqual(job.attempts, 1)
        self.assertEqual(invoice.lines.count(), 1)
        self.assertEqual(invoice.status, Invoice.Status.REVIEW)

    @override_settings(OLLAMA_ENABLED=False)
    def test_worker_records_failure_without_losing_document(self):
        invoice = Invoice.objects.create(
            supplier=self.supplier,
            issued_at=date(2026, 8, 26),
            ocr_text="text fără produse",
        )
        job, _ = enqueue_document(invoice, requested_by=self.staff)

        call_command("process_document_queue", once=True, verbosity=0)

        job.refresh_from_db()
        invoice.refresh_from_db()
        self.assertEqual(job.status, DocumentProcessingJob.Status.ERROR)
        self.assertEqual(invoice.status, Invoice.Status.ERROR)
        self.assertIn("Nu s-au găsit", job.error)
        self.assertEqual(invoice.ocr_text, "text fără produse")

    def test_cancel_restores_state_and_rejects_stale_claim(self):
        from comparator.services.processing_queue import cancel_document_job, claim_next_job, process_claimed_job

        invoice = Invoice.objects.create(supplier=self.supplier, issued_at=date.today(), status=Invoice.Status.REVIEW)
        job, _ = enqueue_document(invoice, requested_by=self.staff)
        cancel_document_job(invoice, job.pk)
        job.refresh_from_db()
        invoice.refresh_from_db()
        self.assertEqual(job.status, DocumentProcessingJob.Status.CANCELED)
        self.assertEqual(invoice.status, Invoice.Status.REVIEW)
        self.assertIsNone(claim_next_job())
        self.assertFalse(process_claimed_job(job))

    def test_transient_retry_and_stale_claim_fencing(self):
        from datetime import timedelta
        from unittest.mock import patch

        from django.utils import timezone

        from comparator.services.ocr import OCRTemporaryError
        from comparator.services.processing_queue import claim_next_job, process_claimed_job, recover_stale_jobs

        invoice = Invoice.objects.create(supplier=self.supplier, issued_at=date.today())
        enqueue_document(invoice)
        first = claim_next_job()
        with patch("comparator.services.processing_queue.process_invoice", side_effect=OCRTemporaryError("Timeout")):
            self.assertFalse(process_claimed_job(first))
        self.assertIsNone(claim_next_job())
        DocumentProcessingJob.objects.filter(pk=first.pk).update(available_at=timezone.now())
        second = claim_next_job()
        self.assertEqual(second.attempts, 2)
        DocumentProcessingJob.objects.filter(pk=second.pk).update(started_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(recover_stale_jobs(), 1)
        DocumentProcessingJob.objects.filter(pk=first.pk).update(available_at=timezone.now())
        third = claim_next_job()
        self.assertFalse(process_claimed_job(second))
        with patch("comparator.services.processing_queue.process_invoice", side_effect=OCRTemporaryError("Timeout")):
            self.assertFalse(process_claimed_job(third))
        third.refresh_from_db()
        self.assertEqual(third.status, DocumentProcessingJob.Status.ERROR)

    def test_active_job_prevents_manual_line_changes(self):
        invoice = Invoice.objects.create(supplier=self.supplier, issued_at=date.today())
        enqueue_document(invoice)
        self.client.force_login(self.staff)
        response = self.client.post(f"/app/facturi/{invoice.pk}/linie/adauga/", {"original_name": "Test"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(invoice.lines.exists())
