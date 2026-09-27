"""
Django management command to load realistic sample data into the Customs Clearance Engine.
Usage:
    python manage.py seed_sample_data [--count 50] [--clear]
"""
import random
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from customs.models import (
    User, Shipment, Declaration, HSCode, Inspection, 
    DutyAssessment, Payment, MLPredictionLog
)

CARRIERS = [
    'Maersk Line',
    'MSC Mediterranean',
    'CMA CGM Logistics',
    'Hapag-Lloyd India',
    'Evergreen Marine Corp',
    'DHL Global Forwarding',
    'FedEx Express Cargo',
    'Air India Cargo Fleet',
]

PORTS = [
    'Nhava Sheva (JNPT) Mumbai',
    'Chennai Sea Port',
    'Mundra Sea Port (Gujarat)',
    'IGI Airport Cargo Terminal Delhi',
    'Kolkata Port (Syama Prasad)',
    'Cochin International Port',
    'Kempegowda Air Cargo Bangalore',
]

ORIGINS = [
    'CN', 'US', 'DE', 'JP', 'KR', 'SG', 'GB', 'AE', 'VN', 'TW', 'IT', 'FR'
]

PRODUCT_SAMPLES = {
    "01012100": ["Thoroughbred Breeding Horses", "Pure-Bred Equestrian Horses"],
    "02071200": ["Frozen Poultry Cuts", "Grade-A Frozen Whole Chicken (IQF)"],
    "10063000": ["Basmati Long Grain Rice", "Parboiled Milled Rice 25kg Bags"],
    "17019900": ["Cane Refined Sugar Bulk", "Industrial Refined White Sugar"],
    "30049099": ["Antibiotic Formulations for Retail", "Cardiovascular Tablets 500mg"],
    "39201090": ["Polymer Packaging Film Rolls", "High-Density Polyethylene Sheets"],
    "40111000": ["Radial Tyres for Passenger Cars", "All-Season Tubeless Tyres 17-inch"],
    "61091000": ["100% Combed Cotton T-Shirts", "Knitted Cotton Apparel Cartons"],
    "72104900": ["Galvanized Steel Coils 1.2mm", "Zinc Coated Flat Steel Sheets"],
    "84713010": ["Commercial Grade 15-inch Laptops", "Portable Computing Workstations"],
    "85171200": ["5G Dual-SIM Smartphones 128GB", "Cellular Handsets with OLED Display"],
    "85287200": ["4K Ultra-HD Smart LED Televisions", "Commercial Display Panels 65-inch"],
    "87032291": ["Compact Petrol Passenger Sedans", "1200cc Motor Car Completely Built Unit"],
    "90183900": ["Diagnostic Ultrasound Transducers", "Electrosurgical Scalpel Sets"],
    "94036000": ["Teakwood Executive Office Desks", "Modular Wooden Workstations"],
}


class Command(BaseCommand):
    help = 'Seed the database with rich, realistic customs data for prototype presentations'

    def add_arguments(self, parser):
        parser.add_argument(
            '--count',
            type=int,
            default=40,
            help='Number of sample shipments to create (default: 40)'
        )
        parser.add_argument(
            '--clear',
            action='store_true',
            help='Delete existing operational shipment data before seeding (preserves superuser)'
        )

    def handle(self, *args, **options):
        if options['clear']:
            self.stdout.write('Clearing existing shipment, payment, and ML records...')
            MLPredictionLog.objects.all().delete()
            Payment.objects.all().delete()
            DutyAssessment.objects.all().delete()
            Inspection.objects.all().delete()
            Declaration.objects.all().delete()
            Shipment.objects.all().delete()
            self.stdout.write(self.style.SUCCESS('Cleared previous shipment dataset!'))

        # 1. Ensure reference users exist
        importer, _ = User.objects.get_or_create(
            username='sample_importer',
            defaults={
                'role': User.Role.IMPORTER_EXPORTER,
                'first_name': 'Rajesh',
                'last_name': 'Verma',
                'organization_name': 'Bharat Global Trade Corp',
                'iec_code': '0598123456',
                'identity_verified': True,
                'phone_number': '+919811223344'
            }
        )
        officer, _ = User.objects.get_or_create(
            username='sample_officer',
            defaults={
                'role': User.Role.CUSTOMS_OFFICER,
                'first_name': 'Pooja',
                'last_name': 'Sharma',
                'organization_name': 'CBIC Assessment Cell (Nhava Sheva)',
                'phone_number': '+919822334455'
            }
        )
        inspector, _ = User.objects.get_or_create(
            username='sample_inspector',
            defaults={
                'role': User.Role.INSPECTOR,
                'first_name': 'Vikram',
                'last_name': 'Singh',
                'organization_name': 'CBIC Preventive Examination Unit',
                'phone_number': '+919833445566'
            }
        )

        # 2. Ensure HS Codes exist
        all_hscodes = list(HSCode.objects.all())
        if not all_hscodes:
            from customs.management.commands.seed_hscodes import Command as SeedHSCodesCmd
            SeedHSCodesCmd().handle()
            all_hscodes = list(HSCode.objects.all())

        count = options['count']
        self.stdout.write(f'Generating {count} realistic prototype shipments with ML inferences...')

        statuses = [
            Shipment.Status.FILED,
            Shipment.Status.UNDER_ASSESSMENT,
            Shipment.Status.INSPECTION_PENDING,
            Shipment.Status.DUTY_PENDING,
            Shipment.Status.DUTY_PAID,
            Shipment.Status.CLEARED,
            Shipment.Status.REJECTED
        ]

        created_count = 0

        for i in range(count):
            try:
                origin = random.choice(ORIGINS)
                port = random.choice(PORTS)
                carrier = random.choice(CARRIERS)
                direction = Shipment.Direction.IMPORT if random.random() < 0.75 else Shipment.Direction.EXPORT
                status = random.choice(statuses)

                days_ago = random.randint(0, 30)
                created_date = timezone.now() - timedelta(days=days_ago, hours=random.randint(1, 23))

                # Realistic risk calculation
                is_high_risk = random.random() < 0.20
                fraud_flag = is_high_risk and (random.random() < 0.60)
                risk_score = round(random.uniform(0.68, 0.94), 2) if is_high_risk else round(random.uniform(0.08, 0.42), 2)
                predicted_days = round(random.uniform(1.2, 4.8), 1)

                shipment = Shipment.objects.create(
                    importer_exporter=importer,
                    direction=direction,
                    carrier_name=carrier,
                    port_of_entry=port,
                    origin_country=origin,
                    status=status,
                    risk_score=risk_score,
                    fraud_flag=fraud_flag,
                    predicted_clearance_days=predicted_days,
                )

                # Set created_at correctly for timeline charts
                Shipment.objects.filter(id=shipment.id).update(created_at=created_date, updated_at=created_date)

                # Declaration with matching realistic commodity
                hs_obj = random.choice(all_hscodes)
                sample_titles = PRODUCT_SAMPLES.get(hs_obj.hs_code, ["Commercial Cargo Consignment", "Specialized Industrial Goods"])
                product_desc = random.choice(sample_titles)
                declared_val = Decimal(str(random.randint(150000, 4800000)))
                qty = Decimal(str(random.randint(10, 800)))

                dec = Declaration.objects.create(
                    shipment=shipment,
                    hs_code=hs_obj,
                    product_description=product_desc,
                    declared_value_inr=declared_val,
                    quantity=qty,
                    unit='units'
                )

                # Duty Assessment
                duty_rate = getattr(hs_obj, 'duty_rate_percent', Decimal('10.0'))
                duty_amount = round(dec.declared_value_inr * (duty_rate / Decimal('100.0')), 2)

                if status in [Shipment.Status.DUTY_PENDING, Shipment.Status.DUTY_PAID, Shipment.Status.CLEARED, Shipment.Status.REJECTED]:
                    DutyAssessment.objects.create(
                        declaration=dec,
                        assessed_value_inr=dec.declared_value_inr,
                        duty_amount_inr=duty_amount,
                        igst_amount_inr=round(duty_amount * Decimal('0.18'), 2),
                        assessed_by=officer
                    )

                # Inspection
                if status in [Shipment.Status.INSPECTION_PENDING, Shipment.Status.DUTY_PENDING, Shipment.Status.DUTY_PAID, Shipment.Status.CLEARED, Shipment.Status.REJECTED]:
                    if status in [Shipment.Status.DUTY_PENDING, Shipment.Status.DUTY_PAID, Shipment.Status.CLEARED]:
                        result = Inspection.Result.PASS_
                        note = "Seal intact. Cargo manifest and container serials verified with bill of entry."
                    elif status == Shipment.Status.REJECTED:
                        result = Inspection.Result.FAIL
                        note = "Discrepancy detected between declared bill of lading weight and physical weighbridge."
                    else:
                        result = Inspection.Result.PENDING
                        note = "Physical examination queue assigned to shed supervisor."

                    Inspection.objects.create(
                        shipment=shipment,
                        inspector=inspector,
                        inspection_type=Inspection.InspectionType.DOCUMENT if not is_high_risk else Inspection.InspectionType.PHYSICAL,
                        result=result,
                        notes=note
                    )

                # Payment
                if status in [Shipment.Status.DUTY_PAID, Shipment.Status.CLEARED]:
                    Payment.objects.create(
                        shipment=shipment,
                        amount_inr=duty_amount,
                        gateway_reference=f'ICEGATE-INR-{100000 + i}',
                        status=Payment.PaymentStatus.COMPLETED,
                        paid_at=created_date + timedelta(days=1, hours=2)
                    )

                if status == Shipment.Status.CLEARED:
                    Shipment.objects.filter(id=shipment.id).update(
                        cleared_at=created_date + timedelta(days=int(predicted_days) or 2)
                    )

                # Generate matching ML Logs so prototype ML pages are populated!
                MLPredictionLog.objects.create(
                    model_name="RISK_SCORER",
                    model_version="v2.1-xgb",
                    shipment=shipment,
                    input_features={
                        "carrier": carrier,
                        "origin": origin,
                        "port": port,
                        "declared_value": float(declared_val)
                    },
                    predicted_value={
                        "risk_score": float(risk_score),
                        "flagged": fraud_flag,
                        "confidence": round(random.uniform(0.85, 0.98), 2)
                    }
                )
                MLPredictionLog.objects.create(
                    model_name="CLEARANCE_ETA",
                    model_version="v1.4-rf",
                    shipment=shipment,
                    input_features={
                        "port": port,
                        "direction": direction,
                        "hs_chapter": hs_obj.chapter
                    },
                    predicted_value={
                        "eta_days": float(predicted_days),
                        "congestion_index": round(random.uniform(0.2, 0.8), 2)
                    }
                )

                created_count += 1
            except Exception as e:
                self.stdout.write(self.style.WARNING(f'Warning on item {i+1}: {str(e)}'))
                continue

        self.stdout.write(
            self.style.SUCCESS(
                f'Prototype dataset ready: Successfully created {created_count} rich shipments with ML predictions, assessments, and payments.'
            )
        )
