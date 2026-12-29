import requests
from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from comparator.models import MetroProductState, MetroScrapeJob

from .monitoring import backup_check, disk_check


def _check(name, status, detail, action=""):
    return {"name": name, "status": status, "detail": detail, "action": action}


def _database_check():
    try:
        connection.ensure_connection()
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
        if pending:
            return _check("Bază de date", "ERROR", f"{len(pending)} migrații neaplicate.", "Rulează migrate")
        engine = "PostgreSQL" if connection.vendor == "postgresql" else connection.vendor
        status = "OK" if connection.vendor == "postgresql" else "WARN"
        return _check("Bază de date", status, f"{engine} conectat · schema este la zi.")
    except Exception:
        return _check("Bază de date", "ERROR", "Conectarea sau verificarea schemei a eșuat.")


def _tesseract_check():
    try:
        import pytesseract

        languages = set(pytesseract.get_languages(config=""))
        requested = set(settings.OCR_LANGUAGE.split("+"))
        missing = requested - languages
        if missing:
            return _check("OCR Tesseract", "ERROR", f"Lipsesc limbile: {', '.join(sorted(missing))}.")
        return _check("OCR Tesseract", "OK", f"Disponibil cu {settings.OCR_LANGUAGE}.")
    except Exception:
        return _check("OCR Tesseract", "ERROR", "Motorul OCR nu este disponibil.")


def _ollama_check():
    if not settings.OLLAMA_ENABLED:
        return _check("Ollama", "WARN", "Dezactivat; rămâne disponibil parserul determinist.")
    try:
        response = requests.get(f"{settings.OLLAMA_URL.rstrip('/')}/api/tags", timeout=2, allow_redirects=False)
        response.raise_for_status()
        if not 200 <= response.status_code < 300:
            raise ValueError("Unexpected Ollama redirect")
        models = {
            row.get("name") or row.get("model")
            for row in response.json().get("models", [])
            if row.get("name") or row.get("model")
        }
        if settings.OLLAMA_MODEL not in models:
            return _check(
                "Ollama",
                "ERROR",
                f"Server activ, dar modelul {settings.OLLAMA_MODEL} nu este instalat.",
                f"ollama pull {settings.OLLAMA_MODEL}",
            )
        return _check("Ollama", "OK", f"Model local disponibil: {settings.OLLAMA_MODEL}.")
    except (requests.RequestException, ValueError, AttributeError, TypeError):
        return _check("Ollama", "WARN", "Serviciul local nu răspunde momentan.")


def _backup_check():
    check = backup_check(timezone.now())
    return _check(check["title"], check["status"], check["detail"])


def _disk_check():
    check = disk_check()
    return _check(check["title"], check["status"], check["detail"])


def _metro_check():
    store = settings.PREFERRED_METRO_STORE.strip() or settings.METRO_STORE_QUERY.strip()
    if not store:
        return _check("Catalog METRO", "ERROR", "Magazinul preferat nu este configurat.")
    states = MetroProductState.objects.filter(store_name__icontains=store)
    latest_job = MetroScrapeJob.objects.filter(status=MetroScrapeJob.Status.COMPLETED).first()
    if not states.exists():
        return _check("Catalog METRO", "WARN", f"{store} configurat, dar fără produse urmărite.")
    last_scan = latest_job.finished_at.strftime("%d.%m.%Y %H:%M") if latest_job and latest_job.finished_at else "necunoscută"
    return _check(
        "Catalog METRO",
        "OK",
        f"{states.filter(available=True).count()} produse disponibile · ultima scanare {last_scan}.",
    )


def system_readiness():
    checks = [
        _database_check(),
        _tesseract_check(),
        _ollama_check(),
        _backup_check(),
        _disk_check(),
        _metro_check(),
        _check(
            "MFA",
            "OK" if settings.MFA_REQUIRED else "WARN",
            "Obligatoriu pentru zona privată." if settings.MFA_REQUIRED else "Opțional în modul local.",
        ),
    ]
    return {
        "checks": checks,
        "ok_count": sum(item["status"] == "OK" for item in checks),
        "warning_count": sum(item["status"] == "WARN" for item in checks),
        "error_count": sum(item["status"] == "ERROR" for item in checks),
    }
