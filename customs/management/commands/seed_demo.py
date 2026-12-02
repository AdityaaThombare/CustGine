"""Deterministic, idempotent DEVELOPMENT/DEMO data for every role.

* Refuses to run unless DEBUG is on (use customs_project.settings_dev) or --force.
* No passwords live in source code: pass --password / set DEMO_PASSWORD, or one
  is generated and printed once. Existing accounts keep their password unless
  --reset-passwords is given.
* Scenarios are built through the real workflow service on a fake clock, so the
  data obeys every rule (DB triggers included) and has realistic timelines.
* Re-running does nothing for scenarios that already exist (matched by a marker
  in the carrier name).
"""
import os
import secrets
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from customs.models import Organization, Port, Shipment, User
from customs.services import documents, workflow

R = User.Role

ORGS = {
    "bharat": ("Bharat Global Trade Corp", "0598123456"),
    "orion": ("Orion Imports Pvt Ltd", "0712345678"),
    "konkan": ("Konkan Agro Exports", "0834567890"),
    "dual": ("Deccan Dual Traders", "0456789012"),
}
USERS = [  # username, role, org key, first, last
    ("demo_importer", R.IMPORTER, "bharat", "Anita", "Singh"),
    ("demo_importer_colleague", R.IMPORTER, "bharat", "Anita", "Singh"),
    ("demo_importer2", R.IMPORTER, "orion", "Anita", "Singh"),
    ("demo_exporter", R.EXPORTER, "konkan", "Anita", "Singh"),
    ("demo_trader", R.IMPORTER_EXPORTER, "dual", "Anita", "Singh"),
    ("demo_officer1", R.CUSTOMS_OFFICER, None, "Anita", "Singh"),
    ("demo_officer2", R.CUSTOMS_OFFICER, None, "Anita", "Singh"),
    ("demo_inspector1", R.INSPECTOR, None, "Anita", "Singh"),
    ("demo_inspector2", R.INSPECTOR, None, "Anita", "Singh"),
    ("demo_analyst", R.DRI_ANALYST, None, "Anita", "Singh"),
    ("demo_admin", R.ADMIN, None, "Anita", "Singh"),
]

PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
       b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 80]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")


class Clock:
    """Patches django.utils.timezone.now so records get historical timestamps."""
    def __init__(self, start):
        self.t = start
        self._patch = mock.patch("django.utils.timezone.now", side_effect=lambda: self.t)

    def __enter__(self):
        self._patch.start()
        return self

    def __exit__(self, *a):
        self._patch.stop()

    def tick(self, hours=3):
        self.t += timedelta(hours=hours)


def pdf(name):
    return SimpleUploadedFile(name, PDF, content_type="application/pdf")


class Command(BaseCommand):
    help = "Create deterministic demo accounts and shipments across every lifecycle stage (development only)."

    def add_arguments(self, parser):
        parser.add_argument("--password", default=os.environ.get("DEMO_PASSWORD"))
        parser.add_argument("--reset-passwords", action="store_true")
        parser.add_argument("--force", action="store_true", help="Allow running with DEBUG off (never do this in production).")

    # ------------------------------------------------------------------ main
    def handle(self, *a, **o):
        if not settings.DEBUG and not o["force"]:
            raise CommandError("seed_demo creates well-known demo accounts and is for development only. "
                               "Use customs_project.settings_dev (DEBUG on), or pass --force knowingly.")
        call_command("seed_hscodes", verbosity=0)
        self.password = o["password"] or secrets.token_urlsafe(14)
        generated = not o["password"]
        self._ports()
        self._users(o["reset_passwords"])
        made = self._scenarios()
        from customs.db_rules import refresh_materialized_views
        refresh_materialized_views()      # analytics API reads the materialized copies
        self.stdout.write(self.style.SUCCESS(f"Demo data ready ({made} new shipment scenario(s))."))
        self.stdout.write("Accounts: " + ", ".join(u[0] for u in USERS))
        if generated:
            self.stdout.write(self.style.WARNING(f"Generated demo password (shown once, only applied to newly created accounts): {self.password}"))
        else:
            self.stdout.write("Demo password: the value you supplied (not stored anywhere).")

    def _ports(self):
        for name, code, t in (("JNPT Nhava Sheva", "INNSA", "SEA"), ("Chennai Port", "INMAA", "SEA"),
                              ("Mundra Port", "INMUN", "SEA"), ("Kolkata Port", "INCCU", "SEA"), ("Bengaluru Air Cargo", "INBLR", "AIR")):
            Port.objects.get_or_create(name=name, defaults={"code": code, "port_type": t})

    def _users(self, reset):
        orgs = {k: Organization.objects.get_or_create(iec_code=iec, defaults={"name": name})[0] for k, (name, iec) in ORGS.items()}
        self.u = {}
        for username, role, org, first, last in USERS:
            user, created = User.objects.get_or_create(username=username, defaults={
                "role": role, "first_name": first, "last_name": last, "email": f"{username}@example.invalid",
                "organization": orgs.get(org), "organization_name": orgs[org].name if org else "",
                "is_staff": role == R.ADMIN, "identity_verified": True, "identity_verification_provider": "demo-manual"})
            if (user.first_name, user.last_name) != (first, last):     # keep the display name in sync on re-runs
                user.first_name, user.last_name = first, last
                user.save(update_fields=["first_name", "last_name"])
            if created or reset:
                user.set_password(self.password)
                user.save()
            self.u[username] = user

    # ---------------------------------------------------------------- helpers
    def _file(self, trader, direction, port, country, lines, key):
        return workflow.file_shipment(trader, direction=direction, carrier_name=f"Demo Carrier [{key}]",
                                      port_of_entry=port, origin_country=country, lines=lines)

    def _run_screening(self, s):
        s.refresh_from_db()
        if s.risk_score is None:     # normally done by the on-commit task; make sure it happened
            from customs.services.analysis import analyze_shipment
            analyze_shipment(s.pk)
            s.refresh_from_db()
        return s

    def _docs(self, s, who, skip=()):
        for item in documents.checklist(s):
            if item["required"] and item["doc_type"] not in skip and not item["uploaded"]:
                workflow.upload_document(who, s, item["doc_type"], pdf(f"{item['doc_type'].lower()}.pdf"))

    def _accept_docs(self, s, officer):
        for d in s.documents.filter(is_current=True, is_internal=False):
            workflow.review_document(officer, d, "ACCEPTED", "Verified against the declaration.")

    def _settle(self, s, clock, days_to_clear):
        """After completing a flow on the fake clock, align cleared_at with the story."""
        cleared = s.created_at + timedelta(days=days_to_clear, hours=clock.t.hour % 7)
        Shipment.objects.filter(pk=s.pk).update(cleared_at=cleared)
        from customs.models import MLPredictionLog
        eta = MLPredictionLog.objects.filter(shipment=s, model_name="CLEARANCE_ETA").order_by("-predicted_at").first()
        if eta:
            eta.actual_outcome = {"actual_days": round((cleared - s.created_at).total_seconds() / 86400, 3)}
            eta.save(update_fields=["actual_outcome"])

    # -------------------------------------------------------------- scenarios
    def _scenarios(self):
        U = self.u
        o1, o2, i1, i2, an = U["demo_officer1"], U["demo_officer2"], U["demo_inspector1"], U["demo_inspector2"], U["demo_analyst"]
        L = lambda hs, v, q, d: {"hs_code": hs, "product_description": d, "declared_value_inr": v, "quantity": q, "unit": "units"}
        now = timezone.now()
        created = 0

        def scenario(key, days_ago, builder):
            nonlocal created
            if Shipment.objects.filter(carrier_name=f"Demo Carrier [{key}]").exists():
                return
            with Clock(now - timedelta(days=days_ago, hours=2)) as clk:
                s = builder(key, clk)
            created += 1
            return s

        def full_clear(trader, direction, port, country, lines, officer, days, inspect_by=None):
            def b(key, clk):
                s = self._file(trader, direction, port, country, lines, key)
                s = self._run_screening(s); clk.tick(5)
                self._docs(s, trader); clk.tick(2)
                workflow.assign_officer(s, officer, officer); self._accept_docs(s, officer)
                workflow.assess_shipment(officer, s, remarks="Assessed at declared value."); clk.tick(4)
                s.refresh_from_db()
                if inspect_by or s.fraud_flag:
                    insp_user = inspect_by or i1
                    workflow.route_after_assessment(officer, s, order_inspection=True, inspection_type="PHYSICAL", reason="Risk-based selection")
                    insp = s.inspections.get(); workflow.assign_inspection(officer, insp, insp_user); clk.tick(20)
                    workflow.record_inspection(insp_user, insp, "PASS", "Goods match documents.", {"docs_match": True, "qty_match": True, "seals_intact": True, "description_match": True})
                else:
                    workflow.route_after_assessment(officer, s)
                clk.tick(6); workflow.pay_sandbox(trader, s); clk.tick(8)
                workflow.release_shipment(officer, s, "All conditions met."); s.refresh_from_db()
                self._settle(s, clk, days)
                return s
            return b

        # ---- fully cleared (successful paths), spread over weeks for the charts
        scenario("I1-cleared-laptops", 34, full_clear(U["demo_importer"], "IMPORT", "JNPT Nhava Sheva", "Japan", [L("84713010", "620000.00", "14", "business laptop computers")], o1, 4))
        scenario("I2-cleared-phones", 27, full_clear(U["demo_importer"], "IMPORT", "Chennai Port", "South Korea", [L("85171200", "950000.00", "50", "5g android smartphone")], o2, 5))
        scenario("I3-cleared-apparel", 19, full_clear(U["demo_importer"], "IMPORT", "Mundra Port", "Japan", [L("61091000", "13000.00", "50", "cotton t-shirt")], o1, 3))
        scenario("I4-cleared-after-inspection", 15, full_clear(U["demo_importer"], "IMPORT", "JNPT Nhava Sheva", "USA", [L("85287200", "1300000.00", "50", "smart led tv")], o2, 7, inspect_by=i2))
        scenario("O1-cleared", 24, full_clear(U["demo_importer2"], "IMPORT", "Bengaluru Air Cargo", "Japan", [L("90183900", "620000.00", "50", "stainless surgical instruments")], o1, 6))
        scenario("T1-cleared-import", 11, full_clear(U["demo_trader"], "IMPORT", "Chennai Port", "Japan", [L("39201090", "6500.00", "50", "polyethylene film rolls")], o2, 3))
        scenario("E1-cleared-export", 22, full_clear(U["demo_exporter"], "EXPORT", "JNPT Nhava Sheva", "USA", [L("17019900", "2100.00", "50", "refined white sugar")], o1, 2))
        scenario("E2-cleared-export", 13, full_clear(U["demo_exporter"], "EXPORT", "Mundra Port", "South Korea", [L("72104900", "3400.00", "50", "galvanized steel sheet")], o2, 3))
        scenario("T2-cleared-export", 8, full_clear(U["demo_trader"], "EXPORT", "Kolkata Port", "USA", [L("40111000", "210000.00", "50", "car tyre")], o1, 3))

        # ---- high-risk shipment needing analyst review (under-invoiced laptops)
        def flagged(key, clk):
            t = U["demo_importer"]
            s = self._run_screening(self._file(t, "IMPORT", "JNPT Nhava Sheva", "USA", [L("84713010", "1000.00", "10", "business laptop computers")], key))
            clk.tick(3); self._docs(s, t); return s
        scenario("I5-high-risk-open", 1, flagged)

        def flagged_reviewed(key, clk):
            t = U["demo_importer2"]
            s = self._run_screening(self._file(t, "IMPORT", "Chennai Port", "South Korea", [L("85171200", "15000.00", "50", "android smartphone")], key))
            clk.tick(3); self._docs(s, t); clk.tick(6)
            workflow.record_risk_review(an, s, "ESCALATE_INSPECTION", "Unit price is about 2% of the reference for this HS code. Recommend physical inspection.")
            workflow.assign_officer(s, o1, o1); self._accept_docs(s, o1)
            workflow.assess_shipment(o1, s)
            workflow.route_after_assessment(o1, s, order_inspection=True, inspection_type="XRAY", reason="Analyst recommendation")
            return s
        scenario("O2-flagged-inspection-open", 2, flagged_reviewed)

        # ---- failed inspection -> rejected
        def failed(key, clk):
            t = U["demo_importer"]
            s = self._run_screening(self._file(t, "IMPORT", "Mundra Port", "USA", [L("30049099", "9000.00", "50", "pharmaceutical tablets")], key))
            clk.tick(3); self._docs(s, t); self._permit(s, t); clk.tick(5)
            workflow.assign_officer(s, o2, o2); self._accept_docs(s, o2)
            workflow.assess_shipment(o2, s)
            workflow.route_after_assessment(o2, s, order_inspection=True, inspection_type="PHYSICAL", reason="Declared value far below reference")
            insp = s.inspections.get(); workflow.assign_inspection(o2, insp, i1); clk.tick(30)
            workflow.record_inspection(i1, insp, "FAIL", "Container holds a different product from the invoice; quantity 3x declared.", {"docs_match": False, "qty_match": False})
            return s
        scenario("I6-failed-inspection", 9, failed)

        # ---- awaiting documents (more information requested)
        def moreinfo(key, clk):
            t = U["demo_importer"]
            s = self._run_screening(self._file(t, "IMPORT", "JNPT Nhava Sheva", "Japan", [L("94036000", "480000.00", "30", "wooden dining table")], key))
            clk.tick(2); self._docs(s, t, skip=("PACKING_LIST",)); clk.tick(8)
            workflow.assign_officer(s, o1, o1)
            workflow.request_info(o1, s, "The packing list is missing and the invoice total does not match the declared value. Please upload both.")
            return s
        scenario("I7-awaiting-documents", 3, moreinfo)

        def export_moreinfo(key, clk):
            t = U["demo_exporter"]
            s = self._run_screening(self._file(t, "EXPORT", "Chennai Port", "Japan", [L("10063000", "3300.00", "50", "basmati rice")], key))
            clk.tick(2); self._docs(s, t, skip=("SHIPPING_BILL",)); clk.tick(6)
            workflow.assign_officer(s, o2, o2)
            workflow.request_info(o2, s, "Rice is a restricted commodity: please upload the export permit and the shipping bill.")
            return s
        scenario("E3-awaiting-permit", 4, export_moreinfo)

        # ---- unpaid duty, duty paid awaiting release, inspection queued, overdue, fresh
        def unpaid(key, clk):
            t = U["demo_importer"]
            s = self._run_screening(self._file(t, "IMPORT", "Chennai Port", "Japan", [L("84713010", "450000.00", "10", "15 inch laptop")], key))
            clk.tick(3); self._docs(s, t); workflow.assign_officer(s, o1, o1); self._accept_docs(s, o1)
            workflow.assess_shipment(o1, s); clk.tick(2)
            if s.fraud_flag:
                raise CommandError("unexpected flag on the unpaid scenario; check the ML artifacts")
            workflow.route_after_assessment(o1, s); return s
        scenario("I8-unpaid-duty", 2, unpaid)

        def paid(key, clk):
            t = U["demo_importer2"]
            s = self._run_screening(self._file(t, "IMPORT", "Mundra Port", "Japan", [L("72104900", "3400.00", "50", "galvanized steel sheet")], key))
            clk.tick(3); self._docs(s, t); workflow.assign_officer(s, o2, o2); self._accept_docs(s, o2)
            workflow.assess_shipment(o2, s); workflow.route_after_assessment(o2, s); clk.tick(6); workflow.pay_sandbox(t, s); return s
        scenario("O3-paid-awaiting-release", 2, paid)

        def inspection_queued(key, clk):
            t = U["demo_exporter"]
            s = self._run_screening(self._file(t, "EXPORT", "JNPT Nhava Sheva", "South Korea", [L("90183900", "620000.00", "50", "medical diagnostic device")], key))
            clk.tick(3); self._docs(s, t); self._permit(s, t); workflow.assign_officer(s, o1, o1); self._accept_docs(s, o1)
            workflow.assess_shipment(o1, s)
            workflow.route_after_assessment(o1, s, order_inspection=True, inspection_type="DOCUMENT", reason="Random selection")
            insp = s.inspections.get(); workflow.assign_inspection(o1, insp, i2, clk.t + timedelta(days=1)); return s
        scenario("E4-inspection-scheduled", 1, inspection_queued)

        def overdue(key, clk):
            t = U["demo_importer2"]
            return self._run_screening(self._file(t, "IMPORT", "Kolkata Port", "USA", [L("17019900", "2000.00", "50", "granulated sugar")], key))
        scenario("O4-overdue-unassigned", 7, overdue)

        def fresh(key, clk):
            t = U["demo_exporter"]
            return self._run_screening(self._file(t, "EXPORT", "Bengaluru Air Cargo", "Japan", [L("85171200", "950000.00", "50", "smartphone")], key))
        scenario("E5-just-filed", 0, fresh)

        def dual_open(key, clk):
            t = U["demo_trader"]
            return self._run_screening(self._file(t, "IMPORT", "Chennai Port", "Japan", [L("61091000", "13000.00", "50", "knit cotton vest")], key))
        scenario("T3-assessment-open", 1, dual_open)
        return created

    def _permit(self, s, who):
        if s.declarations.filter(hs_code__is_restricted=True).exists() and not s.documents.filter(doc_type="PERMIT_LICENSE").exists():
            workflow.upload_document(who, s, "PERMIT_LICENSE", pdf("permit.pdf"))
