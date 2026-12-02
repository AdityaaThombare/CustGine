"""Shared test helpers."""
from itertools import count

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase

from customs.models import Organization, Port, User
from customs.services import workflow

_n = count(1)
PASSWORD = "Str0ng-Test-Passw0rd!"


def make_org(name=None, iec=None, active=True):
    n = next(_n)
    return Organization.objects.create(name=name or f"Org {n}", iec_code=iec or f"IEC{n:07d}", is_active=active)


def make_user(role=User.Role.IMPORTER, username=None, org=None, **extra):
    n = next(_n)
    if org is None and role in User.TRADER_ROLES:
        org = make_org()
    return User.objects.create_user(
        username=username or f"{role.lower()}_{n}", password=PASSWORD, role=role,
        organization=org, organization_name=org.name if org else "", **extra)


def pdf(name="doc.pdf", body=b"%PDF-1.4\n%test document\n"):
    return SimpleUploadedFile(name, body, content_type="application/pdf")


def line(hs="84713010", value="500000.00", qty="10", desc="business laptop computers", unit="units"):
    return {"hs_code": hs, "product_description": desc, "declared_value_inr": value, "quantity": qty, "unit": unit}


class BaseTestCase(TestCase):
    """Seeds tariff + ports once per class; provides lifecycle helpers.
    Runs on PostgreSQL only (the workflow rules are PL/pgSQL)."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_hscodes", verbosity=0)
        for name in ("JNPT Nhava Sheva", "Chennai Port", "Bengaluru Air Cargo"):
            Port.objects.get_or_create(name=name)
        cls.importer = make_user(User.Role.IMPORTER, "imp_a")
        cls.exporter = make_user(User.Role.EXPORTER, "exp_a")
        cls.combined = make_user(User.Role.IMPORTER_EXPORTER, "combo_a")
        cls.officer = make_user(User.Role.CUSTOMS_OFFICER, "officer_a")
        cls.officer2 = make_user(User.Role.CUSTOMS_OFFICER, "officer_b")
        cls.inspector = make_user(User.Role.INSPECTOR, "inspector_a")
        cls.analyst = make_user(User.Role.DRI_ANALYST, "analyst_a")
        cls.admin = make_user(User.Role.ADMIN, "admin_a", is_staff=True)

    # -- helpers ---------------------------------------------------------
    def file(self, trader=None, direction="IMPORT", lines=None, port="JNPT Nhava Sheva", country="Japan"):
        """File a shipment and run the commit hooks (ML screening runs eagerly)."""
        trader = trader or self.importer
        with self.captureOnCommitCallbacks(execute=True):
            s = workflow.file_shipment(
                trader, direction=direction, carrier_name="Maersk Line", port_of_entry=port,
                origin_country=country, lines=lines or [line()])
        s.refresh_from_db()
        return s

    def upload_required_docs(self, shipment, trader=None):
        from customs.services import documents
        trader = trader or shipment.importer_exporter
        for item in documents.checklist(shipment):
            if item["required"] and not item["uploaded"]:
                workflow.upload_document(trader, shipment, item["doc_type"], pdf(f"{item['doc_type'].lower()}.pdf"))

    def assess_and_route(self, shipment, inspect=False):
        self.upload_required_docs(shipment)
        workflow.assess_shipment(self.officer, shipment)
        return workflow.route_after_assessment(self.officer, shipment, order_inspection=inspect,
                                               inspection_type="PHYSICAL" if inspect else None, reason="test")

    def to_duty_pending(self, shipment=None, **kw):
        s = shipment or self.file(**kw)
        s.refresh_from_db()
        if s.fraud_flag:   # flagged shipments must pass an inspection first
            self.assess_and_route(s, inspect=True)
            insp = s.inspections.get()
            workflow.assign_inspection(self.inspector, insp, self.inspector)
            workflow.record_inspection(self.inspector, insp, "PASS", "all good")
        else:
            self.assess_and_route(s)
        s.refresh_from_db()
        return s

    def to_cleared(self, **kw):
        s = self.to_duty_pending(**kw)
        workflow.pay_sandbox(s.importer_exporter, s)
        workflow.release_shipment(self.officer, s)
        s.refresh_from_db()
        return s
