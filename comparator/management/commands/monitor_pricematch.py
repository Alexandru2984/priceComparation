from django.core.management.base import BaseCommand, CommandError

from comparator.services.monitoring import notify_open_incidents, record_monitoring


class Command(BaseCommand):
    help = "Verifică sănătatea PriceMatch, păstrează incidentele și trimite alerte operaționale opționale."

    def add_arguments(self, parser):
        parser.add_argument("--notify", action="store_true", help="Trimite notificări Web Push administratorului.")
        parser.add_argument("--fail-on-error", action="store_true", help="Returnează cod de eroare dacă există probleme critice.")

    def handle(self, *args, **options):
        checks = record_monitoring()
        for check in checks:
            self.stdout.write(f"{check['status']} {check['title']}: {check['detail']}")
        if options["notify"]:
            delivered = notify_open_incidents()
            self.stdout.write(f"Notificări livrate: {delivered}")
        if options["fail_on_error"] and any(check["status"] == "ERROR" for check in checks):
            raise CommandError("Există incidente operaționale critice.")
