import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from comparator.models import DocumentProcessingJob, Invoice

from .invoices import process_invoice
from .ocr import OCRTemporaryError, OCRUnavailable

ACTIVE_STATUSES = [DocumentProcessingJob.Status.PENDING, DocumentProcessingJob.Status.RUNNING]
MAX_ATTEMPTS = 3
logger = logging.getLogger(__name__)


@transaction.atomic
def enqueue_document(invoice, requested_by=None, force_ocr=False):
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    active = invoice.processing_jobs.select_for_update().filter(status__in=ACTIVE_STATUSES).first()
    if active:
        if force_ocr and not active.force_ocr and active.status == DocumentProcessingJob.Status.PENDING:
            active.force_ocr = True
            active.save(update_fields=["force_ocr"])
        return active, False
    job = DocumentProcessingJob.objects.create(
        invoice=invoice,
        requested_by=requested_by if getattr(requested_by, "is_authenticated", False) else None,
        force_ocr=force_ocr,
        previous_invoice_status=invoice.status,
        previous_processing_error=invoice.processing_error,
    )
    invoice.status = Invoice.Status.NEW
    invoice.processing_error = "Documentul a fost adăugat în coada locală de procesare."
    invoice.save(update_fields=["status", "processing_error"])
    return job, True


@transaction.atomic
def claim_next_job():
    job = (
        DocumentProcessingJob.objects.select_for_update(skip_locked=True)
        .filter(status=DocumentProcessingJob.Status.PENDING, available_at__lte=timezone.now())
        .order_by("created_at", "pk")
        .first()
    )
    if not job:
        return None
    job.status = DocumentProcessingJob.Status.RUNNING
    job.started_at = timezone.now()
    job.finished_at = None
    job.attempts += 1
    job.error = ""
    job.save(update_fields=["status", "started_at", "finished_at", "attempts", "error"])
    return job


def _finish_failure(job, invoice, message, retryable=False):
    job.error = message
    if retryable and job.attempts < MAX_ATTEMPTS:
        job.status = DocumentProcessingJob.Status.PENDING
        job.available_at = timezone.now() + timedelta(seconds=30 * 2 ** (job.attempts - 1))
        job.started_at = None
        invoice.status = Invoice.Status.NEW
    else:
        job.status = DocumentProcessingJob.Status.ERROR
        job.finished_at = timezone.now()
        invoice.status = Invoice.Status.ERROR
    invoice.processing_error = message
    invoice.save(update_fields=["status", "processing_error"])
    job.save(update_fields=["status", "error", "available_at", "started_at", "finished_at"])


@transaction.atomic
def process_claimed_job(job):
    # All mutations lock invoice first, then job. Holding those locks prevents a
    # recovery worker from reassigning OCR while this transaction is active.
    invoice = Invoice.objects.select_for_update().filter(pk=job.invoice_id).first()
    if invoice is None:
        return False
    current = DocumentProcessingJob.objects.select_for_update().filter(pk=job.pk).first()
    if (
        current is None or current.status != DocumentProcessingJob.Status.RUNNING
        or current.attempts != job.attempts or current.started_at != job.started_at
    ):
        return False
    try:
        # process_invoice owns an inner savepoint; a failure preserves prior lines.
        process_invoice(invoice, force_ocr=current.force_ocr, created_by=current.requested_by)
    except (OCRUnavailable, ValueError) as exc:
        _finish_failure(current, invoice, str(exc)[:4000], retryable=isinstance(exc, OCRTemporaryError))
        return False
    except Exception as exc:
        logger.error("Document processing job %s failed: %s", current.pk, type(exc).__name__)
        _finish_failure(current, invoice, "Procesarea a eșuat. Verifică documentul și jurnalul workerului.")
        return False
    current.status = DocumentProcessingJob.Status.COMPLETED
    current.finished_at = timezone.now()
    current.error = ""
    current.save(update_fields=["status", "finished_at", "error"])
    return True


@transaction.atomic
def recover_stale_jobs(max_age_minutes=30):
    cutoff = timezone.now() - timedelta(minutes=max_age_minutes)
    candidates = list(DocumentProcessingJob.objects.filter(
        status=DocumentProcessingJob.Status.RUNNING, started_at__lt=cutoff,
    ).values_list("pk", "invoice_id"))
    recovered = 0
    for pk, invoice_id in candidates:
        invoice = Invoice.objects.select_for_update(skip_locked=True).filter(pk=invoice_id).first()
        if invoice is None:
            continue
        job = DocumentProcessingJob.objects.select_for_update(skip_locked=True).filter(
            pk=pk, status=DocumentProcessingJob.Status.RUNNING, started_at__lt=cutoff,
        ).first()
        if job is not None:
            _finish_failure(job, invoice, "Workerul anterior s-a oprit. Verifică procesarea.", retryable=True)
            recovered += 1
    return recovered


@transaction.atomic
def cancel_document_job(invoice, job_id):
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    job = invoice.processing_jobs.select_for_update().filter(pk=job_id, status=DocumentProcessingJob.Status.PENDING).first()
    if job is None:
        raise ValidationError("Doar o procesare în așteptare poate fi anulată.")
    job.status = DocumentProcessingJob.Status.CANCELED
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "finished_at"])
    if job.previous_invoice_status:
        invoice.status = job.previous_invoice_status
    elif invoice.lines.filter(needs_review=True).exists():
        invoice.status = Invoice.Status.REVIEW
    elif invoice.lines.exists():
        invoice.status = Invoice.Status.PROCESSED
    else:
        invoice.status = Invoice.Status.NEW
    invoice.processing_error = job.previous_processing_error
    invoice.save(update_fields=["status", "processing_error"])


def ensure_document_editable(invoice):
    if invoice.processing_jobs.filter(status__in=ACTIVE_STATUSES).exists():
        raise ValidationError("Documentul are o procesare activă. Așteaptă finalizarea sau anulează jobul în așteptare.")
