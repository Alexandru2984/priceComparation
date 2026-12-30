from decimal import Decimal
from pathlib import Path

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import FileResponse, Http404, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render

from .forms import (
    DocumentPagesForm,
    InvoiceEditForm,
    InvoiceForm,
    InvoiceLineForm,
    InvoiceLineFormSet,
)
from .models import (
    DocumentPage,
    DocumentProcessingJob,
    Invoice,
    InvoiceLine,
    InvoiceRevision,
    Product,
    ProductAlias,
)
from .services.documents import (
    add_document_pages,
    delete_document_page,
    duplicate_document_ids,
    lock_document_fingerprints,
    move_document_page,
    upload_fingerprints,
)
from .services.insights import current_metro_offers_prefetch
from .services.inventory import lock_invoice_inventory, sync_invoice_stock, sync_stock_from_line
from .services.invoices import (
    delete_invoice,
    delete_invoice_line,
    reconcile_derived_metro_offer,
    restore_invoice_revision,
    sync_metro_offer_from_line,
    sync_supplier_offer_from_line,
    unreconciled_invoices,
)
from .services.matching import apply_match
from .services.processing_queue import cancel_document_job, enqueue_document, ensure_document_editable
from .services.supplier_profiles import refresh_supplier_profile_metrics


def _page_query(request):
    params = request.GET.copy()
    params.pop("page", None)
    return params.urlencode()


def invoice_evaluation_toggle(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    invoice = get_object_or_404(Invoice, pk=pk)
    invoice.evaluation_sample = not invoice.evaluation_sample
    invoice.save(update_fields=["evaluation_sample"])
    if invoice.evaluation_sample:
        messages.success(request, "Documentul a fost adăugat în setul local de calibrare OCR.")
    else:
        messages.success(request, "Documentul a fost scos din setul de calibrare OCR.")
    return redirect("comparator:invoice_detail", pk=invoice.pk)


def invoice_list(request):
    query = request.GET.get("q", "").strip()[:100]
    selected_status = request.GET.get("status", "").strip()
    selected_type = request.GET.get("type", "").strip()
    invoices = Invoice.objects.select_related("supplier").prefetch_related(
        "lines",
        Prefetch(
            "processing_jobs",
            queryset=DocumentProcessingJob.objects.filter(
                status__in=[
                    DocumentProcessingJob.Status.PENDING,
                    DocumentProcessingJob.Status.RUNNING,
                ]
            ),
            to_attr="active_processing_jobs",
        ),
    )
    if query:
        invoices = invoices.filter(Q(supplier__name__icontains=query) | Q(number__icontains=query))
    if selected_status in Invoice.Status.values:
        invoices = invoices.filter(status=selected_status)
    else:
        selected_status = ""
    if selected_type in Invoice.DocumentType.values:
        invoices = invoices.filter(document_type=selected_type)
    else:
        selected_type = ""
    unbalanced = request.GET.get("reconciliation") == "unbalanced"
    if unbalanced:
        invoices = unreconciled_invoices(invoices)
    invoices = invoices.order_by("-issued_at", "-created_at")
    page_obj = Paginator(invoices, 100).get_page(request.GET.get("page"))
    for invoice in page_obj.object_list:
        lines = list(invoice.lines.all())
        invoice.line_count = len(lines)
        invoice._prefetched_merchandise_total_gross = sum(
            (line.merchandise_total_gross for line in lines), Decimal("0")
        )
    return render(
        request,
        "comparator/invoice_list.html",
        {
            "invoices": page_obj,
            "page_obj": page_obj,
            "page_query": _page_query(request),
            "query": query,
            "selected_status": selected_status,
            "selected_type": selected_type,
            "unbalanced": unbalanced,
            "status_choices": Invoice.Status.choices,
            "type_choices": Invoice.DocumentType.choices,
        },
    )


def document_inbox(request):
    jobs = DocumentProcessingJob.objects.select_related("invoice", "invoice__supplier", "requested_by")
    active_count = jobs.filter(status__in=["PENDING", "RUNNING"]).count()
    status = request.GET.get("status", "")
    if status in DocumentProcessingJob.Status.values:
        jobs = jobs.filter(status=status)
    page_obj = Paginator(jobs, 100).get_page(request.GET.get("page"))
    return render(
        request,
        "comparator/document_inbox.html",
        {
            "jobs": page_obj,
            "page_obj": page_obj,
            "page_query": _page_query(request),
            "active_count": active_count,
            "status": status,
            "statuses": DocumentProcessingJob.Status.choices,
        },
    )


def invoice_create(request):
    form = InvoiceForm(request.POST or None, request.FILES or None)
    if form.is_valid():
        fingerprints = upload_fingerprints(form.cleaned_data["uploads"])
        try:
            with transaction.atomic():
                lock_document_fingerprints(fingerprints)
                duplicates = duplicate_document_ids(fingerprints)
                if duplicates and not form.cleaned_data["allow_duplicate"]:
                    references = ", #".join(map(str, sorted(duplicates)[:20]))
                    raise ValidationError(
                        f"Fișierele există pe documentele #{references}. Selectează din nou fișierele "
                        "și confirmă dacă încărcarea este intenționată."
                    )
                invoice = form.save()
                if fingerprints:
                    add_document_pages(invoice, form.cleaned_data["uploads"], allow_duplicate=form.cleaned_data["allow_duplicate"])
                    Invoice.objects.filter(pk=invoice.pk).update(processing_error="")
        except ValidationError as exc:
            form.add_error(None, exc)
            return render(request, "comparator/invoice_form.html", {"form": form})
        has_files = invoice.document or invoice.pages.exists()
        if form.cleaned_data["process_now"] and (has_files or invoice.ocr_text.strip()):
            enqueue_document(invoice, requested_by=request.user)
            messages.success(request, "Documentul a fost salvat și adăugat în coada locală de procesare.")
        else:
            messages.success(request, "Factura a fost salvată. Poți adăuga liniile manual.")
        return redirect("comparator:invoice_detail", pk=invoice.pk)
    return render(request, "comparator/invoice_form.html", {"form": form})


def invoice_detail(request, pk):
    invoice = get_object_or_404(
        Invoice.objects.select_related("supplier"),
        pk=pk,
    )
    comparison_lines = list(
        invoice.lines.select_related("matched_product").prefetch_related(
            current_metro_offers_prefetch("matched_product__metro_offers")
        )
    )
    invoice._prefetched_merchandise_total_gross = sum(
        (line.merchandise_total_gross for line in comparison_lines), Decimal("0")
    )
    for line in comparison_lines:
        line.invoice = invoice
    rows = [(line, line.comparison()) for line in comparison_lines]
    formset = InvoiceLineFormSet(queryset=invoice.lines.select_related("matched_product"), prefix="lines")
    hashes = [invoice.document_sha256, *invoice.pages.values_list("content_sha256", flat=True)]
    duplicates = Invoice.objects.filter(pk__in=duplicate_document_ids(hashes, invoice.pk)).select_related("supplier")[:20]
    repeated_pages = len([value for value in hashes if value]) != len(set(hashes) - {""})
    return render(
        request,
        "comparator/invoice_detail.html",
        {
            "invoice": invoice,
            "rows": rows,
            "line_formset": formset,
            "page_upload_form": DocumentPagesForm(),
            "revisions": invoice.revisions.select_related("created_by")[:10],
            "processing_job": invoice.processing_jobs.first(),
            "duplicate_documents": duplicates,
            "repeated_pages": repeated_pages,
            "review_line_count": sum(line.needs_review for line in comparison_lines),
            "warning_line_count": sum(bool(line.data_warnings) for line in comparison_lines),
        },
    )


def _locked_edit_invoice(request, invoice_id):
    invoice = get_object_or_404(Invoice, pk=invoice_id)
    if request.method != "POST":
        return invoice
    try:
        ensure_document_editable(invoice)
        invoice = get_object_or_404(Invoice.objects.select_for_update(), pk=invoice_id)
        ensure_document_editable(invoice)
    except ValidationError as exc:
        messages.error(request, exc.message)
        return None
    return invoice


@transaction.atomic
def invoice_edit(request, pk):
    invoice = _locked_edit_invoice(request, pk)
    if invoice is None:
        return redirect("comparator:invoice_detail", pk=pk)
    form = InvoiceEditForm(request.POST or None, instance=invoice)
    if form.is_valid():
        invoice = form.save()
        sync_invoice_stock(invoice)
        messages.success(request, "Datele documentului au fost actualizate.")
        return redirect("comparator:invoice_detail", pk=invoice.pk)
    return render(request, "comparator/form.html", {"form": form, "title": "Editează documentul"})


@transaction.atomic
def invoice_delete(request, pk):
    invoice = _locked_edit_invoice(request, pk)
    if invoice is None:
        return redirect("comparator:invoice_detail", pk=pk)
    if request.method not in {"GET", "POST"}:
        return HttpResponseNotAllowed(["GET", "POST"])
    if request.method == "POST":
        if request.POST.get("confirmation", "").strip().upper() != "STERGE":
            return render(
                request,
                "comparator/invoice_confirm_delete.html",
                {"invoice": invoice, "confirmation_error": True},
                status=400,
            )
        delete_invoice(invoice)
        messages.success(request, "Documentul și fișierele lui au fost șterse.")
        return redirect("comparator:invoice_list")
    return render(request, "comparator/invoice_confirm_delete.html", {"invoice": invoice})


def _private_file_response(field_file):
    if not field_file or not field_file.name:
        raise Http404
    try:
        response = FileResponse(field_file.open("rb"), as_attachment=True, filename=Path(field_file.name).name)
    except FileNotFoundError as exc:
        raise Http404 from exc
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def invoice_file_download(request, pk):
    invoice = get_object_or_404(Invoice, pk=pk)
    return _private_file_response(invoice.document)


def document_page_download(request, pk):
    page = get_object_or_404(DocumentPage, pk=pk)
    return _private_file_response(page.file)


def invoice_pages_add(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    invoice = get_object_or_404(Invoice, pk=pk)
    form = DocumentPagesForm(request.POST, request.FILES)
    if not form.is_valid():
        errors = " ".join(error for field_errors in form.errors.values() for error in field_errors)
        messages.error(request, errors or "Fișierele nu sunt valide.")
        return redirect("comparator:invoice_detail", pk=pk)
    try:
        ensure_document_editable(invoice)
        added = add_document_pages(invoice, form.cleaned_data["uploads"], allow_duplicate=form.cleaned_data["allow_duplicate"])
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, f"Au fost adăugate {added} fișiere. Verifică ordinea și reprocesează OCR.")
    return redirect("comparator:invoice_detail", pk=pk)


def document_page_delete(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    page = get_object_or_404(DocumentPage, pk=pk)
    try:
        ensure_document_editable(page.invoice)
        invoice_id = delete_document_page(page)
    except ValidationError as exc:
        messages.error(request, exc.message)
        return redirect("comparator:invoice_detail", pk=page.invoice_id)
    messages.success(request, "Fișierul a fost șters. Reprocesează OCR când ordinea este corectă.")
    return redirect("comparator:invoice_detail", pk=invoice_id)


def document_page_move(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    page = get_object_or_404(DocumentPage, pk=pk)
    try:
        ensure_document_editable(page.invoice)
        invoice_id, moved = move_document_page(page, request.POST.get("direction", ""))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("comparator:invoice_detail", pk=page.invoice_id)
    if moved:
        messages.success(request, "Ordinea fișierelor a fost actualizată.")
    return redirect("comparator:invoice_detail", pk=invoice_id)


@transaction.atomic
def invoice_process(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    invoice = get_object_or_404(Invoice, pk=pk)
    if invoice.processing_jobs.filter(status__in=["PENDING", "RUNNING"]).exists():
        messages.info(request, "Documentul are deja un job activ.")
        return redirect("comparator:invoice_detail", pk=pk)
    invoice = get_object_or_404(Invoice.objects.select_for_update(), pk=pk)
    if invoice.lines.exists() and request.POST.get("confirm_replace") != "1":
        return render(request, "comparator/invoice_confirm_reprocess.html", {"invoice": invoice})
    job, created = enqueue_document(
        invoice,
        force_ocr=bool(invoice.document or invoice.pages.exists()),
        requested_by=request.user,
    )
    if created:
        messages.success(request, "Documentul a fost adăugat în coada locală pentru reprocesare.")
    else:
        messages.info(request, f"Documentul are deja un job activ: #{job.pk}.")
    return redirect("comparator:invoice_detail", pk=pk)


def invoice_job_cancel(request, pk, job_pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    invoice = get_object_or_404(Invoice, pk=pk)
    try:
        if not invoice.processing_jobs.filter(pk=job_pk, status=DocumentProcessingJob.Status.PENDING).exists():
            raise ValidationError("Doar o procesare în așteptare poate fi anulată.")
        cancel_document_job(invoice, job_pk)
    except ValidationError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "Procesarea în așteptare a fost anulată.")
    return redirect("comparator:invoice_detail", pk=pk)


@transaction.atomic
def invoice_revision_restore(request, pk, revision_pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    if _locked_edit_invoice(request, pk) is None:
        return redirect("comparator:invoice_detail", pk=pk)
    revision = get_object_or_404(InvoiceRevision, pk=revision_pk, invoice_id=pk)
    try:
        restore_invoice_revision(revision, created_by=request.user)
    except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
        messages.error(request, f"Versiunea nu a putut fi restaurată: {exc}")
    else:
        messages.success(request, f"Au fost restaurate {revision.line_count} linii din versiunea aleasă.")
    return redirect("comparator:invoice_detail", pk=pk)


def _save_line(form, invoice=None):
    previous = None
    if form.instance.pk:
        previous = InvoiceLine.objects.filter(pk=form.instance.pk).values("matched_product_id", "needs_review").first()
    user_confirmed = not form.cleaned_data.get("needs_review", True)
    line = form.save(commit=False)
    if invoice:
        line.invoice = invoice
    if line.matched_product_id:
        best_candidate_id = line.match_candidates[0].get("product_id") if line.match_candidates else None
        if best_candidate_id != line.matched_product_id:
            line.match_score = 100
            line.match_gap = 100
            line.match_method = InvoiceLine.MatchMethod.MANUAL
            line.match_corrected = bool(best_candidate_id)
    else:
        apply_match(line)
    line.needs_review = not user_confirmed
    if line.invoice.supplier.is_metro and not line.needs_review and not line.matched_product_id:
        line.matched_product, _ = Product.objects.get_or_create(
            name=line.original_name.strip(),
            brand="",
            base_unit=line.base_unit,
        )
        line.match_score = 100
        line.match_gap = 100
        line.match_method = InvoiceLine.MatchMethod.MANUAL
    line.save()
    metro_offer = sync_metro_offer_from_line(line)
    if (
        previous
        and not previous["needs_review"]
        and (previous["matched_product_id"] != line.matched_product_id or line.needs_review)
    ):
        reconcile_derived_metro_offer(line.invoice, previous["matched_product_id"])
    sync_supplier_offer_from_line(line)
    sync_stock_from_line(line)
    if line.matched_product_id and not line.needs_review:
        ProductAlias.objects.update_or_create(
            supplier=line.invoice.supplier,
            alias=line.original_name.strip(),
            defaults={"product": line.matched_product},
        )
    if line.invoice.lines.filter(needs_review=True).exists():
        line.invoice.status = Invoice.Status.REVIEW
    else:
        line.invoice.status = Invoice.Status.PROCESSED
    line.invoice.save(update_fields=["status"])
    refresh_supplier_profile_metrics(line.invoice.supplier)
    return line, metro_offer


@transaction.atomic
def invoice_lines_review(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    invoice = _locked_edit_invoice(request, pk)
    if invoice is None:
        return redirect("comparator:invoice_detail", pk=pk)
    formset = InvoiceLineFormSet(request.POST, queryset=invoice.lines.all(), prefix="lines")
    if not formset.is_valid():
        rows = [
            (line, line.comparison())
            for line in invoice.lines.select_related("matched_product").prefetch_related(
                "matched_product__metro_offers__volume_tiers"
            )
        ]
        messages.error(request, "Unele valori nu sunt valide. Corectează câmpurile marcate.")
        return render(
            request,
            "comparator/invoice_detail.html",
            {
                "invoice": invoice,
                "rows": rows,
                "line_formset": formset,
                "page_upload_form": DocumentPagesForm(),
                "revisions": invoice.revisions.select_related("created_by")[:10],
            },
            status=400,
        )
    lock_invoice_inventory(invoice, {
        form.cleaned_data["matched_product"].pk for form in formset
        if form.cleaned_data.get("matched_product")
    })
    saved = 0
    for form in formset:
        if not form.instance.pk:
            continue
        if form.cleaned_data.get("DELETE"):
            delete_invoice_line(form.instance)
            continue
        _save_line(form)
        saved += 1
    messages.success(request, f"Au fost verificate și salvate {saved} linii.")
    return redirect("comparator:invoice_detail", pk=invoice.pk)


@transaction.atomic
def line_create(request, pk):
    invoice = _locked_edit_invoice(request, pk)
    if invoice is None:
        return redirect("comparator:invoice_detail", pk=pk)
    form = InvoiceLineForm(request.POST or None, instance=InvoiceLine(invoice=invoice))
    if form.is_valid():
        _, metro_offer = _save_line(form, invoice)
        message = "Linia a fost adăugată."
        if metro_offer:
            message += " Prețul de referință METRO a fost actualizat."
        messages.success(request, message)
        return redirect("comparator:invoice_detail", pk=pk)
    return render(request, "comparator/form.html", {"form": form, "title": "Linie de produs nouă"})


@transaction.atomic
def line_edit(request, pk):
    line = get_object_or_404(InvoiceLine, pk=pk)
    if _locked_edit_invoice(request, line.invoice_id) is None:
        return redirect("comparator:invoice_detail", pk=line.invoice_id)
    line = get_object_or_404(InvoiceLine, pk=pk)
    form = InvoiceLineForm(request.POST or None, instance=line)
    if form.is_valid():
        _, metro_offer = _save_line(form)
        message = "Linia a fost actualizată, iar asocierea va fi memorată."
        if metro_offer:
            message += " Prețul de referință METRO a fost actualizat automat."
        messages.success(request, message)
        return redirect("comparator:invoice_detail", pk=line.invoice_id)
    return render(request, "comparator/form.html", {"form": form, "title": "Corectează linia"})


@transaction.atomic
def line_delete(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    line = get_object_or_404(InvoiceLine, pk=pk)
    invoice_id = line.invoice_id
    if _locked_edit_invoice(request, invoice_id) is None:
        return redirect("comparator:invoice_detail", pk=invoice_id)
    line = get_object_or_404(InvoiceLine, pk=pk)
    delete_invoice_line(line)
    messages.success(request, "Linia a fost ștearsă.")
    return redirect("comparator:invoice_detail", pk=invoice_id)
