import os
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from comparator.models import (
    DocumentProcessingJob,
    Invoice,
    OperationalHeartbeat,
    OperationalIncident,
    PushSubscription,
    Supplier,
)
from comparator.services.monitoring import (
    MONITOR_KEY,
    WORKER_KEY,
    backup_check,
    collect_checks,
    heartbeat,
    load_check,
    monitoring_summary,
    notify_open_incidents,
    record_monitoring,
)


def signal(status="WARN"):
    return {"code": "test", "title": "Semnal test", "status": status, "detail": "Detaliu test"}


class MonitoringTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("monitor-owner")
        self.operator = get_user_model().objects.create_user("monitor-operator", is_staff=True)

    def test_worker_and_stalled_queue_are_detected(self):
        now = timezone.now()
        self.assertEqual(next(row for row in collect_checks(now) if row["code"] == "worker")["status"], "ERROR")
        heartbeat(WORKER_KEY)
        self.assertEqual(next(row for row in collect_checks() if row["code"] == "worker")["status"], "OK")
        invoice = Invoice.objects.create(supplier=Supplier.objects.create(name="Monitor"),
                                         issued_at=timezone.localdate())
        job = DocumentProcessingJob.objects.create(
            invoice=invoice, status=DocumentProcessingJob.Status.RUNNING, started_at=now - timedelta(hours=2),
        )
        heartbeat(WORKER_KEY, OperationalHeartbeat.State.RUNNING, job.pk)
        checks = {row["code"]: row for row in collect_checks()}
        self.assertEqual(checks["document_queue"]["status"], "ERROR")
        OperationalHeartbeat.objects.filter(pk=WORKER_KEY).update(last_seen_at=now - timedelta(hours=2))
        self.assertEqual(next(row for row in collect_checks() if row["code"] == "worker")["status"], "ERROR")

    def test_backup_marker_freshness_and_missing_file(self):
        with TemporaryDirectory() as directory:
            marker = Path(directory) / "verified"
            with override_settings(MONITOR_BACKUP_SUCCESS_FILE=str(marker), MONITOR_BACKUP_MAX_AGE_HOURS=48):
                self.assertEqual(backup_check(timezone.now())["status"], "ERROR")
                marker.write_text("verified")
                self.assertEqual(backup_check(timezone.now())["status"], "OK")
                old = (timezone.now() - timedelta(hours=60)).timestamp()
                os.utime(marker, (old, old))
                self.assertEqual(backup_check(timezone.now())["status"], "WARN")

    @patch("comparator.services.monitoring.collect_checks")
    def test_incident_reconciliation_and_history(self, collect):
        collect.return_value = [signal()]
        record_monitoring()
        record_monitoring()
        incident = OperationalIncident.objects.get()
        self.assertIsNone(incident.resolved_at)
        self.assertEqual(monitoring_summary()["warnings"], 1)
        self.assertFalse(monitoring_summary()["monitor_stale"])
        collect.return_value = [signal("ERROR")]
        record_monitoring()
        incident.refresh_from_db()
        self.assertEqual(incident.severity, "ERROR")
        collect.return_value = [signal("OK")]
        record_monitoring()
        incident.refresh_from_db()
        self.assertIsNotNone(incident.resolved_at)
        self.assertEqual(monitoring_summary()["errors"], 0)
        collect.return_value = [signal()]
        record_monitoring()
        self.assertEqual(OperationalIncident.objects.count(), 2)
        self.assertEqual(OperationalIncident.objects.filter(resolved_at__isnull=True).count(), 1)

    @override_settings(WEBPUSH_VAPID_PRIVATE_KEY="test-private-key", WEBPUSH_VAPID_PUBLIC_KEY="test-public-key")
    @patch("comparator.services.monitoring.send_push")
    @patch("comparator.services.monitoring.collect_checks", return_value=[signal()])
    def test_push_is_owner_scoped_and_deduplicated(self, collect, send):
        for user, endpoint in ((self.admin, "admin"), (self.operator, "operator")):
            PushSubscription.objects.create(
                user=user, endpoint=f"https://fcm.googleapis.com/wp/{endpoint}",
                p256dh="a" * 65, auth="b" * 24,
            )
        record_monitoring()
        send.return_value = True
        self.assertEqual(notify_open_incidents(), 1)
        self.assertEqual(notify_open_incidents(), 0)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.args[0].user_id, self.admin.pk)
        incident = OperationalIncident.objects.get()
        self.assertIsNotNone(incident.last_notified_at)

    @override_settings(WEBPUSH_VAPID_PRIVATE_KEY="test-private-key", WEBPUSH_VAPID_PUBLIC_KEY="test-public-key")
    @patch("comparator.services.monitoring.send_push", return_value=False)
    @patch("comparator.services.monitoring.collect_checks", return_value=[signal()])
    def test_failed_notification_retries_without_false_success(self, collect, send):
        PushSubscription.objects.create(user=self.admin, endpoint="https://fcm.googleapis.com/wp/admin",
                                        p256dh="a" * 65, auth="b" * 24)
        record_monitoring()
        self.assertEqual(notify_open_incidents(), 0)
        self.assertEqual(notify_open_incidents(), 0)
        self.assertEqual(send.call_count, 1)
        self.assertIsNone(OperationalIncident.objects.get().last_notified_at)
        OperationalIncident.objects.update(last_notification_attempt_at=timezone.now() - timedelta(minutes=16))
        send.return_value = True
        self.assertEqual(notify_open_incidents(), 1)
        self.assertIsNotNone(OperationalIncident.objects.get().last_notified_at)

    @patch("comparator.services.monitoring.collect_checks", return_value=[signal("ERROR")])
    def test_operations_refresh_is_admin_only_and_command_fails_when_requested(self, collect):
        self.client.force_login(self.operator)
        self.assertEqual(self.client.post("/app/operare/verifica/").status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get("/app/operare/verifica/").status_code, 405)
        self.assertRedirects(self.client.post("/app/operare/verifica/"), "/app/operare/")
        response = self.client.get("/app/operare/")
        self.assertContains(response, "Semnal test")
        self.assertTrue(OperationalHeartbeat.objects.filter(pk=MONITOR_KEY).exists())
        with self.assertRaises(CommandError):
            call_command("monitor_pricematch", fail_on_error=True, verbosity=0)

    def test_one_off_processing_preserves_long_running_worker_heartbeat(self):
        heartbeat(WORKER_KEY)
        previous = OperationalHeartbeat.objects.get(pk=WORKER_KEY).last_seen_at
        call_command("process_document_queue", once=True, verbosity=0)
        worker = OperationalHeartbeat.objects.get(pk=WORKER_KEY)
        self.assertEqual(worker.state, OperationalHeartbeat.State.IDLE)
        self.assertEqual(worker.last_seen_at, previous)

    @patch("comparator.management.commands.process_document_queue.close_old_connections")
    @patch("comparator.management.commands.process_document_queue.signal.signal")
    @patch("comparator.management.commands.process_document_queue.time.sleep")
    def test_continuous_worker_reports_idle_and_graceful_stop(self, sleep, signals, close_connections):
        def stop_after_poll(_seconds):
            worker = OperationalHeartbeat.objects.get(pk=WORKER_KEY)
            self.assertEqual(worker.state, OperationalHeartbeat.State.IDLE)
            handler = signals.call_args_list[0].args[1]
            handler(None, None)

        sleep.side_effect = stop_after_poll
        call_command("process_document_queue", verbosity=0)
        worker = OperationalHeartbeat.objects.get(pk=WORKER_KEY)
        self.assertEqual(worker.state, OperationalHeartbeat.State.STOPPED)


    def test_cleanup_retains_unresolved_incidents(self):
        old = timezone.now() - timedelta(days=40)
        opened = OperationalIncident.objects.create(
            code="open", title="Deschis", severity="ERROR", detail="Test", opened_at=old, last_seen_at=old,
        )
        resolved = OperationalIncident.objects.create(
            code="resolved", title="Rezolvat", severity="WARN", detail="Test",
            opened_at=old, last_seen_at=old, resolved_at=old,
        )
        call_command("cleanup_pricematch", activity_days=30, confirm=True, verbosity=0)
        self.assertTrue(OperationalIncident.objects.filter(pk=opened.pk).exists())
        self.assertFalse(OperationalIncident.objects.filter(pk=resolved.pk).exists())


    @patch("comparator.services.monitoring.os.sched_getaffinity", return_value=set(range(10)))
    @patch("comparator.services.monitoring.os.getloadavg", return_value=(100.0, 60.0, 40.0))
    def test_sustained_host_load_is_an_operational_error(self, get_load, affinity):
        check = load_check()
        self.assertEqual(check["status"], "ERROR")
        self.assertIn("10 procesoare", check["detail"])
