"""PostgreSQL integration tests: the database itself refuses illegal changes,
whatever the application layer does. These talk to the ORM/SQL directly,
bypassing customs.services, on purpose."""
from decimal import Decimal

from django.db import DatabaseError, connection, transaction
from django.test import TestCase

from customs import db_rules
from customs.db import set_db_actor
from customs.models import (
    AuditLog, Declaration, DutyAssessment, HSCode, Inspection, Payment, RiskReview, Shipment, User,
)
from .factories import BaseTestCase, make_user

S = Shipment.Status


def refuses(test, fragment=None):
    """Context manager: the block must raise a DatabaseError (optionally containing text)."""
    class _Ctx:
        def __enter__(self_inner):
            self_inner.atomic = transaction.atomic()
            self_inner.atomic.__enter__()

        def __exit__(self_inner, exc_type, exc, tb):
            self_inner.atomic.__exit__(exc_type, exc, tb)   # rolls back the savepoint
            test.assertIsNotNone(exc, "the database accepted an illegal change")
            test.assertTrue(issubclass(exc_type, DatabaseError), f"unexpected {exc_type}: {exc}")
            if fragment:
                test.assertIn(fragment, str(exc))
            return True
    return _Ctx()


class DbBase(BaseTestCase):
    def raw_shipment(self, status=S.FILED, with_decl=True, owner=None, direction="IMPORT", flag=False):
        s = Shipment.objects.create(importer_exporter=owner or self.importer, direction=direction,
                                    carrier_name="C", port_of_entry="JNPT Nhava Sheva", origin_country="Japan")
        if with_decl:
            Declaration.objects.create(shipment=s, hs_code_id="84713010", product_description="laptops",
                                       declared_value_inr=Decimal("100000"), quantity=Decimal("5"))
        s.refresh_from_db()
        if flag:
            Shipment.objects.filter(pk=s.pk).update(fraud_flag=True)
        if status not in (S.FILED, S.UNDER_ASSESSMENT):
            raise ValueError("use helpers to reach later states")
        return s

    def force_status(self, s, status):
        """Test-only: move status via SQL-level update of a legal path."""
        order = [S.UNDER_ASSESSMENT, S.DUTY_PENDING, S.DUTY_PAID, S.CLEARED]
        s.refresh_from_db()
        return s

    def assess(self, s):
        for d in s.declarations.all():
            DutyAssessment.objects.create(declaration=d, assessed_by=self.officer)

    def to_duty_pending(self, s):
        self.assess(s)
        s.refresh_from_db()
        s.status = S.DUTY_PENDING
        s.save()
        return s


class WorkflowTransitionRules(DbBase):
    def test_every_illegal_jump_from_filed(self):
        for target in (S.CLEARED, S.DUTY_PAID, S.REJECTED, S.DUTY_PENDING, S.INSPECTION_PENDING, S.MORE_INFO_REQUIRED):
            s = self.raw_shipment(with_decl=False)
            with refuses(self, "Illegal shipment status transition"):
                s.status = target
                s.save()

    def test_filed_to_assessment_needs_a_declaration(self):
        s = self.raw_shipment(with_decl=False)
        with refuses(self, "no declarations"):
            s.status = S.UNDER_ASSESSMENT
            s.save()

    def test_declaration_insert_moves_filed_to_assessment(self):
        s = self.raw_shipment()
        self.assertEqual(s.status, S.UNDER_ASSESSMENT)

    def test_assessment_to_cleared_or_paid_is_illegal(self):
        for target in (S.CLEARED, S.DUTY_PAID):
            s = self.raw_shipment()
            with refuses(self, "Illegal shipment status transition"):
                s.status = target
                s.save()

    def test_duty_pending_requires_every_declaration_assessed(self):
        s = self.raw_shipment()
        with refuses(self, "every declaration needs a duty assessment"):
            s.status = S.DUTY_PENDING
            s.save()

    def test_duty_pending_allowed_once_assessed(self):
        s = self.to_duty_pending(self.raw_shipment())
        self.assertEqual(s.status, S.DUTY_PENDING)

    def test_flagged_shipment_cannot_reach_duty_pending_without_passed_inspection(self):
        s = self.raw_shipment(flag=True)
        self.assess(s)
        s.refresh_from_db()
        with refuses(self, "without a passed inspection"):
            s.status = S.DUTY_PENDING
            s.save()

    def test_open_inspection_blocks_duty_pending(self):
        s = self.raw_shipment()
        self.assess(s)
        Inspection.objects.create(shipment=s, inspection_type="PHYSICAL", requested_by=self.officer)
        s.refresh_from_db()
        with refuses(self, "inspection is still open"):
            s.status = S.DUTY_PENDING
            s.save()

    def test_more_info_required_round_trip_and_blocks_duty(self):
        s = self.raw_shipment()
        s.status = S.MORE_INFO_REQUIRED
        s.save()
        with refuses(self, "Illegal shipment status transition"):
            s.status = S.DUTY_PENDING
            s.save()
        s.status = S.UNDER_ASSESSMENT
        s.save()

    def test_terminal_states_are_final(self):
        s = self.raw_shipment()
        s.status = S.REJECTED
        s.save()
        for target in (S.UNDER_ASSESSMENT, S.DUTY_PENDING, S.CLEARED):
            with refuses(self, "Illegal shipment status transition"):
                s.status = target
                s.save()

    def test_duty_paid_needs_matching_completed_payment(self):
        s = self.to_duty_pending(self.raw_shipment())
        with refuses(self, "do not match assessed duty"):
            s.status = S.DUTY_PAID
            s.save()

    def test_clearance_rules(self):
        s = self.to_duty_pending(self.raw_shipment())
        total = sum(a.duty_amount_inr + a.igst_amount_inr for a in DutyAssessment.objects.filter(declaration__shipment=s))
        Payment.objects.create(shipment=s, amount_inr=total, status="COMPLETED")
        s.status = S.DUTY_PAID
        s.save()
        s.status = S.CLEARED
        s.save()
        s.refresh_from_db()
        self.assertIsNotNone(s.cleared_at)


class InspectionRules(DbBase):
    def test_failed_inspection_rejects_shipment_in_the_database(self):
        s = self.raw_shipment()
        i = Inspection.objects.create(shipment=s, inspection_type="XRAY", requested_by=self.officer)
        i.inspector, i.result, i.notes = self.inspector, "FAIL", "contraband found in container"
        i.save()
        s.refresh_from_db()
        self.assertEqual(s.status, S.REJECTED)

    def test_failed_inspection_needs_explanation(self):
        s = self.raw_shipment()
        with refuses(self, "chk_inspection_fail_has_notes"):
            Inspection.objects.create(shipment=s, inspector=self.inspector, inspection_type="XRAY", result="FAIL", notes="  ")

    def test_inspection_results_are_final(self):
        s = self.raw_shipment()
        i = Inspection.objects.create(shipment=s, inspector=self.inspector, inspection_type="DOCUMENT", result="PASS")
        with refuses(self, "can no longer be changed"):
            i.result = "FAIL"; i.notes = "retro fail"; i.save()
        with refuses(self, "can no longer be changed"):
            Inspection.objects.filter(pk=i.pk).update(notes="edited")

    def test_result_requires_inspector_and_inspector_role(self):
        s = self.raw_shipment()
        with refuses(self, "needs an assigned inspector"):
            Inspection.objects.create(shipment=s, inspection_type="DOCUMENT", result="PASS")
        with refuses(self, "Only an inspector"):
            Inspection.objects.create(shipment=s, inspector=self.officer, inspection_type="DOCUMENT")

    def test_no_inspection_on_unfiled_or_closed_shipment(self):
        filed = self.raw_shipment(with_decl=False)
        with refuses(self, "cannot be opened"):
            Inspection.objects.create(shipment=filed, inspection_type="DOCUMENT")

    def test_failed_shipment_can_never_be_cleared(self):
        s = self.raw_shipment()
        Inspection.objects.create(shipment=s, inspector=self.inspector, inspection_type="PHYSICAL", result="FAIL", notes="seized goods")
        s.refresh_from_db()
        with refuses(self, "Illegal shipment status transition"):
            s.status = S.CLEARED
            s.save()


class AssessmentRules(DbBase):
    def test_amounts_come_from_tariff_not_from_input(self):
        s = self.raw_shipment()
        d = s.declarations.get()
        with refuses(self, "differs from computed tariff duty"):
            DutyAssessment.objects.create(declaration=d, assessed_by=self.officer, duty_amount_inr=Decimal("1.00"))
        with refuses(self, "differs from computed tariff IGST"):
            DutyAssessment.objects.create(declaration=d, assessed_by=self.officer, igst_amount_inr=Decimal("1.00"))
        a = DutyAssessment.objects.create(declaration=d, assessed_by=self.officer)
        a.refresh_from_db()
        self.assertEqual(a.assessed_value_inr, Decimal("100000.00"))
        self.assertEqual(a.igst_amount_inr, Decimal("18000.00"))     # 0% duty, 18% IGST

    def test_only_officers_can_assess(self):
        d = self.raw_shipment().declarations.get()
        for u in (self.admin, self.inspector, self.analyst, self.importer):
            with refuses(self, "Only a customs officer"):
                DutyAssessment.objects.create(declaration=d, assessed_by=u)

    def test_no_assessment_before_the_shipment_is_under_assessment(self):
        s = self.raw_shipment()
        s.status = S.REJECTED
        s.save()
        d = s.declarations.get()
        with refuses(self, "Duty cannot be assessed"):
            DutyAssessment.objects.create(declaration=d, assessed_by=self.officer)

    def test_assessment_locked_after_payment_and_declaration_frozen(self):
        s = self.to_duty_pending(self.raw_shipment())
        total = sum(a.duty_amount_inr + a.igst_amount_inr for a in DutyAssessment.objects.filter(declaration__shipment=s))
        Payment.objects.create(shipment=s, amount_inr=total, status="COMPLETED")
        a = DutyAssessment.objects.get(declaration__shipment=s)
        with refuses(self, "locked"):
            a.assessed_value_inr = Decimal("1.00"); a.duty_amount_inr = None; a.igst_amount_inr = None; a.save()
        with refuses(self, "locked"):
            a.delete()
        d = s.declarations.get()
        with refuses(self, "cannot be changed while the shipment is"):
            d.declared_value_inr = Decimal("1.00"); d.save()

    def test_declaration_cannot_change_under_a_live_assessment(self):
        s = self.raw_shipment()
        self.assess(s)
        d = s.declarations.get()
        with refuses(self, "already has a duty assessment"):
            d.declared_value_inr = Decimal("5.00"); d.save()


class PaymentRules(DbBase):
    def test_completed_payment_requires_duty_pending_and_exact_amount(self):
        s = self.raw_shipment()
        with refuses(self, "can only be completed while the shipment is DUTY_PENDING"):
            Payment.objects.create(shipment=s, amount_inr=Decimal("1"), status="COMPLETED")
        s = self.to_duty_pending(s)
        with refuses(self, "does not match the assessed duty"):
            Payment.objects.create(shipment=s, amount_inr=Decimal("1.00"), status="COMPLETED")

    def test_completed_payment_is_immutable(self):
        s = self.to_duty_pending(self.raw_shipment())
        total = sum(a.duty_amount_inr + a.igst_amount_inr for a in DutyAssessment.objects.filter(declaration__shipment=s))
        p = Payment.objects.create(shipment=s, amount_inr=total, status="COMPLETED")
        with refuses(self, "can no longer be altered"):
            p.amount_inr = Decimal("1"); p.save()
        with refuses(self, "can no longer be altered"):
            p.status = "FAILED"; p.save()

    def test_negative_amount_rejected(self):
        s = self.raw_shipment()
        with refuses(self, "chk_payment_amount_positive"):
            Payment.objects.create(shipment=s, amount_inr=Decimal("-5"))


class PartyAndConstraintRules(DbBase):
    def test_shipment_owner_must_be_a_matching_trader(self):
        with refuses(self, "importer/exporter account"):
            Shipment.objects.create(importer_exporter=self.officer, direction="IMPORT", carrier_name="c",
                                    port_of_entry="p", origin_country="o")
        with refuses(self, "only own IMPORT"):
            Shipment.objects.create(importer_exporter=self.importer, direction="EXPORT", carrier_name="c",
                                    port_of_entry="p", origin_country="o")
        with refuses(self, "only own EXPORT"):
            Shipment.objects.create(importer_exporter=self.exporter, direction="IMPORT", carrier_name="c",
                                    port_of_entry="p", origin_country="o")

    def test_only_an_officer_can_be_assigned(self):
        s = self.raw_shipment()
        with refuses(self, "Only a customs officer can be assigned"):
            s.assigned_officer = self.inspector; s.save()
        s.assigned_officer = self.officer; s.save()

    def test_only_analysts_record_risk_reviews(self):
        s = self.raw_shipment()
        with refuses(self, "Only a DRI analyst"):
            RiskReview.objects.create(shipment=s, analyst=self.officer, decision="FALSE_POSITIVE", notes="x" * 20)
        with refuses(self, "chk_riskreview_notes_present"):
            RiskReview.objects.create(shipment=s, analyst=self.analyst, decision="FALSE_POSITIVE", notes="   ")

    def test_check_constraints(self):
        s = self.raw_shipment()
        with refuses(self, "chk_quantity_positive"):
            Declaration.objects.create(shipment=s, hs_code_id="84713010", product_description="q0", declared_value_inr=1, quantity=0)
        with refuses(self, "chk_declared_value_positive"):
            Declaration.objects.create(shipment=s, hs_code_id="84713010", product_description="neg", declared_value_inr=-1, quantity=1)
        with refuses(self, "uq_declaration_shipment_hs_product"):
            Declaration.objects.create(shipment=s, hs_code_id="84713010", product_description="laptops", declared_value_inr=1, quantity=1)
        with refuses(self, "chk_risk_score_range"):
            Shipment.objects.filter(pk=s.pk).update(risk_score=1.5)

    def test_referential_integrity(self):
        s = self.raw_shipment()
        with refuses(self):
            HSCode.objects.filter(pk="84713010").delete()   # PROTECT: declarations reference it
        with refuses(self):
            with connection.cursor() as c:
                c.execute("INSERT INTO customs_payment (shipment_id, amount_inr, status, gateway_reference, is_sandbox, receipt_number, created_at) "
                          "VALUES (999999999, 1, 'PENDING', '', true, '', now())", [])
                c.execute("SET CONSTRAINTS ALL IMMEDIATE")


class AuditRules(DbBase):
    def test_audit_row_with_actor_for_shipment_update(self):
        s = self.raw_shipment()
        with transaction.atomic():
            set_db_actor("alice.customs")
            s.carrier_name = "Changed Carrier"
            s.save()
        row = AuditLog.objects.filter(table_name="customs_shipment", record_id=str(s.pk), action="UPDATE").first()
        self.assertEqual(row.changed_by, "alice.customs")
        self.assertEqual(row.old_value["carrier_name"], "C")
        self.assertEqual(row.new_value["carrier_name"], "Changed Carrier")

    def test_audit_covers_new_tables_and_strips_passwords(self):
        u = make_user("IMPORTER")
        ins = AuditLog.objects.get(table_name="customs_user", record_id=str(u.pk), action="INSERT")
        self.assertNotIn("password", ins.new_value)
        u.is_active = False
        u.save()
        upd = AuditLog.objects.filter(table_name="customs_user", record_id=str(u.pk), action="UPDATE").first()
        self.assertFalse(upd.new_value["is_active"])
        self.assertTrue(upd.old_value["is_active"])
        HSCode.objects.filter(pk="84713010").update(duty_rate_percent=Decimal("1.00"))
        self.assertTrue(AuditLog.objects.filter(table_name="customs_hscode", record_id="84713010", action="UPDATE").exists())

    def test_login_timestamp_noise_is_not_audited(self):
        u = make_user("IMPORTER")
        before = AuditLog.objects.filter(table_name="customs_user", record_id=str(u.pk)).count()
        from django.utils import timezone
        User.objects.filter(pk=u.pk).update(last_login=timezone.now())
        self.assertEqual(AuditLog.objects.filter(table_name="customs_user", record_id=str(u.pk)).count(), before)

    def test_audit_log_is_append_only(self):
        entry = AuditLog.objects.first() or AuditLog.objects.create(table_name="t", record_id="1", action="INSERT")
        with refuses(self, "append-only"):
            AuditLog.objects.filter(pk=entry.pk).update(changed_by="tampered")
        with refuses(self, "append-only"):
            AuditLog.objects.filter(pk=entry.pk).delete()


class InstallationTests(TestCase):
    def test_rules_install_is_idempotent_and_complete(self):
        db_rules.apply_db_rules()
        db_rules.apply_db_rules()
        self.assertEqual(db_rules.check_db_rules(), ([], []))

    def test_analytics_views_are_queryable(self):
        with connection.cursor() as c:
            for v in db_rules.REQUIRED_VIEWS:
                c.execute(f"SELECT * FROM {v} LIMIT 1")
