"""Add one idempotent, clearly labeled sample shipment for each exam date."""
from datetime import datetime, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from customs.management.commands.seed_demo import Clock
from customs.models import HSCode, Port, Shipment, User
from customs.services import workflow


START = datetime(2026, 11, 12, 10, 0, tzinfo=timezone.get_current_timezone())
END = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.get_current_timezone())
MARKER = "Exam Sample ["
HS_CODES = ("84713010", "85171200", "61091000", "30049099", "85076000",
            "39233090", "84151010", "85414300", "87089900", "94036000")
PORTS = ("JNPT Nhava Sheva", "Chennai Port", "Mundra Port", "Kolkata Port", "Bengaluru Air Cargo")


class Command(BaseCommand):
    help = "Create one sample shipment per day from 12 through 28 November 2026 (safe to rerun)."

    def handle(self, *args, **options):
        try:
            trader = User.objects.get(username="demo_importer")
            {name: Port.objects.get(name=name) for name in set(PORTS)}
            hs_objs = {code: HSCode.objects.get(pk=code) for code in set(HS_CODES)}
        except (User.DoesNotExist, Port.DoesNotExist, HSCode.DoesNotExist) as exc:
            raise CommandError("Demo importer, ports, or tariff codes are missing. Run `python manage.py seed_demo` first.") from exc

        if not trader.is_trader:
            raise CommandError("demo_importer is not a trader account.")

        made = 0
        day = START
        index = 0
        while day <= END:
            marker = f"{MARKER}{day:%Y-%m-%d}]"
            if not Shipment.objects.filter(carrier_name=marker).exists():
                hs = hs_objs[HS_CODES[index % len(HS_CODES)]]
                port_name = PORTS[index % len(PORTS)]
                direction = "EXPORT" if index % 4 == 2 else "IMPORT"
                country = "USA" if direction == "EXPORT" else ("South Korea" if index % 3 else "Japan")
                lines = [{
                    "hs_code": hs.pk,
                    "product_description": f"Exam sample: {hs.description[:160]}",
                    "declared_value_inr": Decimal(125000 + index * 23750),
                    "quantity": Decimal(5 + index % 11),
                    "unit": "units",
                }]
                with Clock(day) as clock:
                    shipment = workflow.file_shipment(
                        trader, direction=direction, carrier_name=marker,
                        port_of_entry=port_name, origin_country=country, lines=lines,
                    )
                    Shipment.objects.filter(pk=shipment.pk).update(is_demo=True)
                made += 1
            day += timedelta(days=1)
            index += 1

        self.stdout.write(self.style.SUCCESS(
            f"Exam sample data ready: {made} new shipment(s), one per day from 2026-11-12 through 2026-11-28."
        ))
        self.stdout.write(f"Total labeled exam shipments: {Shipment.objects.filter(carrier_name__startswith=MARKER).count()}.")
