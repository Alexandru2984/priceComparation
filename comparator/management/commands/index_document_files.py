import hashlib

from django.core.management.base import BaseCommand
from django.db import transaction

from comparator.models import DocumentPage, Invoice
from comparator.validators import MAX_DOCUMENT_TOTAL_SIZE


class Command(BaseCommand):
    help = "Index existing document files for duplicate detection without changing their contents."

    def handle(self, *args, **options):
        indexed = skipped = 0
        for model, file_field, hash_field in (
            (Invoice, "document", "document_sha256"),
            (DocumentPage, "file", "content_sha256"),
        ):
            ids = model.objects.filter(**{hash_field: ""}).exclude(**{file_field: ""}).values_list("pk", flat=True)
            for pk in ids.iterator(chunk_size=100):
                with transaction.atomic():
                    obj = model.objects.select_for_update().filter(pk=pk, **{hash_field: ""}).first()
                    if obj is None:
                        continue
                    field = getattr(obj, file_field)
                    try:
                        if field.size > MAX_DOCUMENT_TOTAL_SIZE:
                            skipped += 1
                            continue
                        with field.open("rb") as source:
                            digest = hashlib.file_digest(source, "sha256").hexdigest()
                    except OSError:
                        skipped += 1
                        continue
                    setattr(obj, hash_field, digest)
                    obj.save(update_fields=[hash_field])
                    indexed += 1
        self.stdout.write(f"Indexed: {indexed}; unreadable or oversized: {skipped}")
