"""
Seeds a realistic subset of HS codes based on the actual Indian Customs
Tariff chapter structure (publicly published by CBIC), so demo data isn't
arbitrary. This is a representative subset for prototype purposes, not the
full ~12,000-line tariff schedule.
"""
from decimal import Decimal
from django.core.management.base import BaseCommand
from customs.models import HSCode

# (hs_code, description, chapter, duty_rate_percent, igst_rate_percent, is_restricted)
HS_CODE_SEED_DATA = [
    ("01012100", "Live horses, pure-bred breeding animals", "01", 30.00, 5.00, True),
    ("02071200", "Frozen chicken, not cut in pieces", "02", 30.00, 5.00, True),
    ("10063000", "Semi-milled or wholly milled rice", "10", 70.00, 5.00, True),
    ("17019900", "Refined sugar", "17", 50.00, 5.00, False),
    ("30049099", "Medicaments (other), for retail sale", "30", 10.00, 12.00, True),
    ("39201090", "Plates, sheets, film of polymers of ethylene", "39", 10.00, 18.00, False),
    ("40111000", "New pneumatic tyres, of rubber, for motor cars", "40", 15.00, 28.00, False),
    ("61091000", "T-shirts, singlets, of cotton, knitted", "61", 20.00, 12.00, False),
    ("72104900", "Flat-rolled iron/steel, plated/coated with zinc", "72", 12.50, 18.00, False),
    ("84713010", "Personal computers / laptops", "84", 0.00, 18.00, False),
    ("85171200", "Smartphones / mobile telephones", "85", 20.00, 18.00, False),
    ("85287200", "Colour television receivers/monitors", "85", 20.00, 18.00, False),
    ("87032291", "Motor cars, petrol engine 1000-1500cc", "87", 60.00, 28.00, False),
    ("90183900", "Medical instruments and appliances (other)", "90", 7.50, 12.00, True),
    ("94036000", "Wooden furniture (other)", "94", 25.00, 18.00, False),
]


class Command(BaseCommand):
    help = "Seeds a representative subset of Indian Customs Tariff HS codes."

    def handle(self, *args, **options):
        created, updated = 0, 0
        for code, desc, chapter, duty, igst, restricted in HS_CODE_SEED_DATA:
            obj, was_created = HSCode.objects.update_or_create(
                hs_code=code,
                defaults=dict(
                    description=desc,
                    chapter=chapter,
                    duty_rate_percent=Decimal(str(duty)),
                    igst_rate_percent=Decimal(str(igst)),
                    is_restricted=restricted,
                ),
            )
            created += int(was_created)
            updated += int(not was_created)

        self.stdout.write(self.style.SUCCESS(
            f"HS code seed complete: {created} created, {updated} updated."
        ))
