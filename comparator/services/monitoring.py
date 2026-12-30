import json
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from axes.models import AccessAttempt
from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from comparator.models import (
    ActivityLog,
    DocumentProcessingJob,
    InventoryItem,
    InventoryLot,
    MetroScrapeJob,
    OperationalHeartbeat,
    OperationalIncident,
    PushSubscription,
)

from .integrity import audit_data_integrity
from .inventory import inventory_intelligence, inventory_with_balance
from .notifications import send_push, webpush_configured

WORKER_KEY = "document_worker"
MONITOR_KEY = "monitor"
EXPORT_VIEWS = [
    "comparator:data_export_download", "comparator:catalog_export",
    "comparator:weekly_report_export", "comparator:supplier_report_export",
    "comparator:commercial_report_export", "comparator:purchase_order_export",
]


def heartbeat(key, state=OperationalHeartbeat.State.IDLE, job_id=None):
    OperationalHeartbeat.objects.update_or_create(
        key=key, defaults={"state": state, "job_id": job_id, "last_seen_at": timezone.now()},
    )


def _check(code, title, status, detail):
    return {"code": code, "title": title, "status": status, "detail": detail}


def _worker_check(now):
    worker = OperationalHeartbeat.objects.filter(key=WORKER_KEY).first()
    if not worker or worker.state == OperationalHeartbeat.State.STOPPED:
        return _check("worker", "Worker OCR", "ERROR", "Workerul nu a raportat activitate sau este oprit.")
    minutes = settings.MONITOR_WORKER_IDLE_MINUTES
    if worker.state == OperationalHeartbeat.State.RUNNING and DocumentProcessingJob.objects.filter(
        pk=worker.job_id, status=DocumentProcessingJob.Status.RUNNING
    ).exists():
        minutes = settings.MONITOR_JOB_STALE_MINUTES
    if worker.last_seen_at < now - timedelta(minutes=minutes):
        return _check("worker", "Worker OCR", "ERROR", "Ultimul semnal al workerului a expirat.")
    return _check("worker", "Worker OCR", "OK", "Workerul a raportat activitate recentă.")


def _document_check(now):
    jobs = DocumentProcessingJob.objects.all()
    pending = jobs.filter(status=DocumentProcessingJob.Status.PENDING,
                          created_at__lt=now - timedelta(minutes=15)).count()
    stalled = jobs.filter(status=DocumentProcessingJob.Status.RUNNING).filter(
        Q(started_at__lt=now - timedelta(minutes=settings.MONITOR_JOB_STALE_MINUTES)) | Q(started_at__isnull=True)
    ).count()
    failed = jobs.filter(status=DocumentProcessingJob.Status.ERROR, finished_at__gte=now - timedelta(hours=24)).count()
    status = "ERROR" if stalled else "WARN" if pending or failed else "OK"
    return _check("document_queue", "Coada documentelor", status,
                  f"{pending} joburi în așteptare de peste 15 min, {stalled} blocate, {failed} erori în 24h.")


def _metro_check(now):
    failed = MetroScrapeJob.objects.filter(
        status=MetroScrapeJob.Status.ERROR, created_at__gte=now - timedelta(hours=24),
    ).count()
    stale = False
    if settings.METRO_AUTOMATION_ENABLED:
        cutoff = now - timedelta(days=settings.METRO_FULL_SCAN_INTERVAL_DAYS + 1)
        stale = not MetroScrapeJob.objects.filter(
            scan_type=MetroScrapeJob.ScanType.FULL, status=MetroScrapeJob.Status.COMPLETED, finished_at__gte=cutoff,
        ).exists()
    status = "WARN" if failed or stale else "OK"
    detail = f"{failed} scanări eșuate în ultimele 24h."
    if stale:
        detail += " Scanarea completă programată nu este la zi."
    elif not settings.METRO_AUTOMATION_ENABLED:
        detail += " Automatizarea programată este oprită."
    return _check("metro", "Scanări METRO", status, detail)


def _access_checks(now):
    since = now - timedelta(hours=24)
    failures = AccessAttempt.objects.filter(attempt_time__gte=since).aggregate(total=Sum("failures_since_start"))["total"] or 0
    logs = ActivityLog.objects.filter(created_at__gte=since)
    denied = logs.filter(outcome=ActivityLog.Outcome.DENIED).count()
    errors = logs.filter(outcome=ActivityLog.Outcome.ERROR).count()
    exports = logs.filter(
        created_at__gte=now - timedelta(hours=1), outcome=ActivityLog.Outcome.SUCCESS, view_name__in=EXPORT_VIEWS,
    ).count()
    return [
        _check("login_failures", "Încercări de autentificare", "WARN" if failures >= settings.MONITOR_LOGIN_FAILURE_LIMIT else "OK",
               f"{failures} eșecuri în încercările Axes recente."),
        _check("private_requests", "Acces și erori aplicație", "WARN" if denied >= 5 or errors >= 5 else "OK",
               f"{denied} cereri refuzate și {errors} erori în ultimele 24h."),
        _check("export_volume", "Volum exporturi", "WARN" if exports >= settings.MONITOR_EXPORT_LIMIT else "OK",
               f"{exports} descărcări în ultima oră."),
    ]


def _latest_backup_timestamp():
    # A configured marker must be maintained only by the successful backup workflow.
    if settings.MONITOR_BACKUP_SUCCESS_FILE:
        marker = Path(settings.MONITOR_BACKUP_SUCCESS_FILE)
        return marker.stat().st_mtime if marker.is_file() and not marker.is_symlink() else None
    latest = None
    for directory in (Path(settings.BASE_DIR) / "backups").glob("pricematch-*"):
        if directory.is_symlink():
            continue
        manifest = directory / "manifest.json"
        try:
            if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 128 * 1024:
                continue
            data = json.loads(manifest.read_text(encoding="utf-8"))
            files = data.get("files", {})
            if data.get("format") != 1 or not isinstance(files, dict) or "data.json.gz" not in files:
                continue
            if not all(name in {"data.json.gz", "media.tar.gz"} and
                       (directory / name).is_file() and not (directory / name).is_symlink() for name in files):
                continue
            timestamp = manifest.stat().st_mtime
            latest = max(latest, timestamp) if latest is not None else timestamp
        except (OSError, ValueError, AttributeError):
            continue
    return latest


def backup_check(now):
    try:
        timestamp = _latest_backup_timestamp()
    except OSError:
        timestamp = None
    if timestamp is None:
        return _check("backup", "Backup", "ERROR", "Nu a fost găsit un manifest sau marcaj de backup valid.")
    created = datetime.fromtimestamp(timestamp, tz=timezone.get_current_timezone())
    hours = (now - created).total_seconds() / 3600
    limit = settings.MONITOR_BACKUP_MAX_AGE_HOURS
    if hours < -1:
        return _check("backup", "Backup", "ERROR", "Marcajul de backup are o dată viitoare.")
    status = "ERROR" if hours > limit * 2 else "WARN" if hours > limit else "OK"
    return _check("backup", "Backup", status, f"Ultima confirmare: acum {max(0, hours):.1f} ore; prag {limit} ore.")


def disk_check():
    try:
        usage = shutil.disk_usage(settings.BASE_DIR)
    except OSError:
        return _check("disk", "Spațiu pe disc", "ERROR", "Spațiul disponibil nu a putut fi verificat.")
    percent = usage.free * 100 / usage.total
    status = "ERROR" if percent < 5 else "WARN" if percent < 15 else "OK"
    return _check("disk", "Spațiu pe disc", status, f"{percent:.1f}% disponibil ({usage.free / 1024**3:.1f} GB).")



def load_check():
    try:
        load_one, load_five, load_fifteen = os.getloadavg()
        cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    except (OSError, AttributeError):
        return _check("host_load", "Încărcare sistem", "WARN", "Încărcarea sistemului nu a putut fi verificată.")
    ratio = load_five / max(cores, 1)
    status = "ERROR" if ratio >= 4 else "WARN" if ratio >= 2 else "OK"
    return _check(
        "host_load", "Încărcare sistem", status,
        f"Load average 1/5/15 min: {load_one:.1f} / {load_five:.1f} / {load_fifteen:.1f}; {cores} procesoare disponibile.",
    )


def _stock_check():
    with_lots = InventoryItem.objects.filter(pk__in=InventoryLot.objects.values("inventory_item_id"))
    rows = inventory_intelligence(inventory_with_balance(with_lots))
    conflicts = sum(row["allocation_conflict"] for row in rows)
    expired = sum(bool(row["expired"]) for row in rows)
    expiring = sum(bool(row["expiring"]) for row in rows)
    negative = inventory_with_balance(InventoryItem.objects.filter(active=True)).filter(_current_quantity__lt=0).count()
    status = "ERROR" if conflicts or negative else "WARN" if expired or expiring else "OK"
    return _check("stock", "Stoc și expirări", status,
                  f"{conflicts} alocări neconcordante, {negative} stocuri negative, {expired} produse expirate, {expiring} aproape de expirare.")


def collect_checks(now=None):
    now = now or timezone.now()
    integrity = audit_data_integrity()
    integrity_status = "ERROR" if integrity["error_count"] else "WARN" if integrity["warning_count"] else "OK"
    return [
        _worker_check(now), _document_check(now), _metro_check(now), *_access_checks(now),
        backup_check(now), disk_check(), load_check(), _stock_check(),
        _check("integrity", "Integritate date", integrity_status,
               f"{integrity['error_count']} erori și {integrity['warning_count']} avertismente."),
        _check("mfa", "Autentificare în doi pași", "WARN" if settings.PRODUCTION and not settings.MFA_REQUIRED else "OK",
               "MFA obligatoriu." if settings.MFA_REQUIRED else "MFA nu este obligatoriu în configurația curentă."),
    ]


@transaction.atomic
def record_monitoring():
    now = timezone.now()
    monitor, _ = OperationalHeartbeat.objects.get_or_create(
        key=MONITOR_KEY, defaults={"state": OperationalHeartbeat.State.RUNNING, "last_seen_at": now},
    )
    monitor = OperationalHeartbeat.objects.select_for_update().get(pk=monitor.pk)
    now = timezone.now()
    checks = collect_checks(now)
    open_incidents = {incident.code: incident for incident in OperationalIncident.objects.filter(resolved_at__isnull=True)}
    for check in checks:
        incident = open_incidents.get(check["code"])
        if check["status"] == "OK":
            if incident:
                incident.resolved_at = now
                incident.save(update_fields=["resolved_at"])
            continue
        if not incident:
            OperationalIncident.objects.create(
                code=check["code"], title=check["title"], severity=check["status"],
                detail=check["detail"], opened_at=now, last_seen_at=now,
            )
            continue
        if incident.severity == "WARN" and check["status"] == "ERROR":
            incident.last_notified_at = None
            incident.last_notification_attempt_at = None
        incident.severity = check["status"]
        incident.detail = check["detail"]
        incident.last_seen_at = now
        incident.save(update_fields=["severity", "detail", "last_seen_at", "last_notified_at", "last_notification_attempt_at"])
    monitor.state = OperationalHeartbeat.State.IDLE
    monitor.last_seen_at = now
    monitor.save(update_fields=["state", "last_seen_at"])
    return checks


def monitoring_subscriptions():
    return PushSubscription.objects.filter(active=True, user__is_active=True, user__is_staff=True, user__is_superuser=True)


def notify_open_incidents():
    if not webpush_configured() or not monitoring_subscriptions().exists():
        return 0
    now = timezone.now()
    reminder = now - timedelta(hours=settings.MONITOR_NOTIFICATION_REPEAT_HOURS)
    retry = now - timedelta(minutes=15)
    with transaction.atomic():
        incidents = list(
            OperationalIncident.objects.select_for_update().filter(resolved_at__isnull=True).filter(
                Q(last_notified_at__isnull=True) | Q(last_notified_at__lt=reminder)
            ).filter(Q(last_notification_attempt_at__isnull=True) | Q(last_notification_attempt_at__lt=retry))
        )
        if not incidents:
            return 0
        ids = [incident.pk for incident in incidents]
        OperationalIncident.objects.filter(pk__in=ids).update(last_notification_attempt_at=now)
    payload = {
        "title": "PriceMatch · monitorizare",
        "body": f"{len(ids)} semnale operaționale necesită atenție. Deschide centrul de operare.",
        "url": "/app/operare/", "tag": "pricematch-operations",
    }
    delivered = sum(send_push(subscription, payload) for subscription in monitoring_subscriptions())
    if delivered:
        OperationalIncident.objects.filter(pk__in=ids).update(last_notified_at=timezone.now())
    return delivered


def monitoring_summary():
    monitor = OperationalHeartbeat.objects.filter(key=MONITOR_KEY).first()
    worker = OperationalHeartbeat.objects.filter(key=WORKER_KEY).first()
    incidents = OperationalIncident.objects.filter(resolved_at__isnull=True)
    return {
        "monitor": monitor, "worker": worker, "worker_check": _worker_check(timezone.now()),
        "monitor_stale": not monitor or monitor.last_seen_at < timezone.now() - timedelta(minutes=15),
        "errors": incidents.filter(severity=OperationalIncident.Severity.ERROR).count(),
        "warnings": incidents.filter(severity=OperationalIncident.Severity.WARN).count(),
        "incidents": incidents.order_by("severity", "-opened_at"),
        "resolved": OperationalIncident.objects.filter(resolved_at__isnull=False).order_by("-resolved_at")[:20],
        "push_ready": webpush_configured() and monitoring_subscriptions().exists(),
    }
