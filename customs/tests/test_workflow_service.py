"""Shipment lifecycle through the workflow service (role checks, business
rules, timeline, notifications)."""
from decimal import Decimal

from django.core.exceptions import PermissionDenied

from customs.models import (
    DutyAssessment, MLPredictionLog, Notification, Payment, RiskReview, Shipment, ShipmentEvent,
)
from customs.services import duty, workflow
from customs.services.workflow import WorkflowError
from .factories import BaseTestCase, line

S = Shipment.Status


class FilingTests(BaseTestCase):
    def test_filing_moves_to_assessment_and_runs_ml_screening(self):
        s = self.file()
        self.assertEqual(s.status, S.UNDER_ASSESSMENT)
        self.assertIsNotNone(s.risk_score)
        self.assertIsNotNone(s.predicted_clearance_days)
        self.assertTrue(s.predicted_clearance_low <= s.predicted_clearance_days <= s.predicted_clearance_high)
        names = set(MLPredictionLog.objects.filter(shipment=s).values_list("model_name", flat=True))
        self.assertEqual(names, {"RISK_SCORER", "CLEARANCE_ETA", "HS_SUGGESTER"})
        self.assertTrue(s.events.filter(kind=ShipmentEvent.Kind.FILED).exists())
        self.assertTrue(Notification.objects.filter(user=self.officer, shipment=s).exists())

    def test_ml_screening_never_changes_status(self):
        s = self.file(lines=[line(value="1000.00", qty="10")])   # absurdly cheap laptops -> very high risk
        self.assertEqual(s.status, S.UNDER_ASSESSMENT)
        self.assertTrue(s.fraud_flag)

    def test_exporter_cannot_file_import_and_vice_versa(self):
        with self.assertRaises(PermissionDenied):
            workflow.file_shipment(self.exporter, direction="IMPORT", carrier_name="x", port_of_entry="Chennai Port",
                                   origin_country="Japan", lines=[line()])
        with self.assertRaises(PermissionDenied):
            workflow.file_shipment(self.importer, direction="EXPORT", carrier_name="x", port_of_entry="Chennai Port",
                                   origin_country="Japan", lines=[line()])

    def test_only_japan_usa_south_korea_are_accepted(self):
        for ok in ("Japan", "USA", "South Korea", "japan"):
            self.assertIn(self.file(country=ok).origin_country, ("Japan", "USA", "South Korea"))
        for bad in ("China", "Germany", "", "Atlantis"):
            with self.assertRaisesMessage(WorkflowError, "Japan, USA, South Korea"):
                workflow.file_shipment(self.importer, direction="IMPORT", carrier_name="x", port_of_entry="Chennai Port",
                                       origin_country=bad, lines=[line()])

    def test_staff_cannot_file(self):
        with self.assertRaises(PermissionDenied):
            workflow.file_shipment(self.officer, direction="IMPORT", carrier_name="x", port_of_entry="Chennai Port",
                                   origin_country="Japan", lines=[line()])

    def test_combined_legacy_account_can_file_both_directions(self):
        a = self.file(self.combined, "IMPORT")
        b = self.file(self.combined, "EXPORT")
        self.assertEqual((a.direction, b.direction), ("IMPORT", "EXPORT"))

    def test_unknown_port_and_hs_code_rejected(self):
        with self.assertRaises(WorkflowError):
            workflow.file_shipment(self.importer, direction="IMPORT", carrier_name="x", port_of_entry="Atlantis Port",
                                   origin_country="Japan", lines=[line()])
        with self.assertRaises(WorkflowError):
            workflow.file_shipment(self.importer, direction="IMPORT", carrier_name="x", port_of_entry="Chennai Port",
                                   origin_country="Japan", lines=[line(hs="99999999")])


class AssessmentTests(BaseTestCase):
    def test_duty_matches_server_side_formula(self):
        s = self.file(lines=[line(hs="84713010", value="500000.00")])
        self.upload_required_docs(s)
        workflow.assess_shipment(self.officer, s)
        a = DutyAssessment.objects.get(declaration__shipment=s)
        expected = duty.compute_duty(Decimal("500000.00"), Decimal("0.00"), Decimal("18.00"))
        self.assertEqual((a.duty_amount_inr, a.igst_amount_inr), (expected["duty"], expected["igst"]))
        self.assertEqual(a.assessed_by, self.officer)

    def test_python_preview_equals_database_trigger_for_many_values(self):
        for hs, rate_d, rate_i in (("61091000", "20.00", "12.00"), ("87032291", "60.00", "28.00"), ("17019900", "50.00", "5.00")):
            for v in ("1.00", "999.99", "123456.78", "7777777.77"):
                s = self.file(lines=[line(hs=hs, value=v, qty="1", desc=f"item {hs} {v}")])
                self.upload_required_docs(s)
                workflow.assess_shipment(self.officer, s)
                a = DutyAssessment.objects.get(declaration__shipment=s)
                exp = duty.compute_duty(Decimal(v), Decimal(rate_d), Decimal(rate_i))
                self.assertEqual((a.duty_amount_inr, a.igst_amount_inr), (exp["duty"], exp["igst"]), (hs, v))

    def test_only_officers_assess(self):
        s = self.file()
        for user in (self.importer, self.inspector, self.analyst, self.admin):
            with self.assertRaises(PermissionDenied):
                workflow.assess_shipment(user, s)

    def test_assigned_to_other_officer_blocks_assessment(self):
        s = self.file()
        workflow.assign_officer(s, self.officer, self.officer)
        with self.assertRaises(PermissionDenied):
            workflow.assess_shipment(self.officer2, s)

    def test_routing_requires_assessment_and_documents(self):
        s = self.file()
        with self.assertRaisesMessage(WorkflowError, "Assess every declaration"):
            workflow.route_after_assessment(self.officer, s)
        workflow.assess_shipment(self.officer, s)
        with self.assertRaisesMessage(WorkflowError, "Required documents outstanding"):
            workflow.route_after_assessment(self.officer, s)

    def test_high_risk_cannot_go_straight_to_duty(self):
        s = self.file(lines=[line(value="1000.00")])
        self.assertTrue(s.fraud_flag)
        self.upload_required_docs(s)
        workflow.assess_shipment(self.officer, s)
        with self.assertRaisesMessage(WorkflowError, "high-risk flag"):
            workflow.route_after_assessment(self.officer, s)
        s.refresh_from_db()
        self.assertEqual(s.status, S.UNDER_ASSESSMENT)

    def test_reclassification_withdraws_assessment_and_logs(self):
        s = self.file()
        self.upload_required_docs(s)
        workflow.assess_shipment(self.officer, s)
        decl = s.declarations.get()
        workflow.reclassify_declaration(self.officer, decl, "85171200", "Goods are phones, not laptops")
        decl.refresh_from_db()
        self.assertEqual(decl.hs_code_id, "85171200")
        self.assertFalse(DutyAssessment.objects.filter(declaration=decl).exists())
        self.assertTrue(s.events.filter(kind=ShipmentEvent.Kind.RECLASSIFIED).exists())


class InfoRequestTests(BaseTestCase):
    def test_request_and_response_cycle(self):
        s = self.file()
        workflow.request_info(self.officer, s, "Please provide the packing list.")
        s.refresh_from_db()
        self.assertEqual(s.status, S.MORE_INFO_REQUIRED)
        self.assertTrue(Notification.objects.filter(user=self.importer, shipment=s, level="WARNING").exists())
        with self.assertRaises(PermissionDenied):
            workflow.respond_info(self.exporter, s, "not mine")
        workflow.respond_info(self.importer, s, "Uploaded.")
        s.refresh_from_db()
        self.assertEqual(s.status, S.UNDER_ASSESSMENT)
        self.assertEqual(s.comments.count(), 2)

    def test_cannot_assess_while_information_requested(self):
        s = self.file()
        workflow.request_info(self.officer, s, "Need more details please")
        with self.assertRaises(WorkflowError):
            workflow.assess_shipment(self.officer, s)


class InspectionFlowTests(BaseTestCase):
    def _inspected(self):
        s = self.file()
        self.assess_and_route(s, inspect=True)
        s.refresh_from_db()
        self.assertEqual(s.status, S.INSPECTION_PENDING)
        return s, s.inspections.get()

    def test_failed_inspection_rejects_and_cannot_be_bypassed(self):
        s, insp = self._inspected()
        with self.assertRaisesMessage(WorkflowError, "explanation"):
            workflow.record_inspection(self.inspector, insp, "FAIL", "")
        workflow.record_inspection(self.inspector, insp, "FAIL", "Goods differ from invoice: counterfeit labels.")
        s.refresh_from_db()
        self.assertEqual(s.status, S.REJECTED)
        with self.assertRaises(WorkflowError):
            workflow.pay_sandbox(self.importer, s)
        with self.assertRaises(WorkflowError):
            workflow.release_shipment(self.officer, s)
        # the trader is told, but not the findings
        n = Notification.objects.filter(user=self.importer, shipment=s).latest("id")
        self.assertNotIn("counterfeit", n.message)

    def test_pass_moves_to_duty_pending_and_creates_sandbox_payment(self):
        s, insp = self._inspected()
        workflow.assign_inspection(self.officer, insp, self.inspector)
        workflow.record_inspection(self.inspector, insp, "PASS", "")
        s.refresh_from_db()
        self.assertEqual(s.status, S.DUTY_PENDING)
        pay = s.payments.get()
        self.assertTrue(pay.is_sandbox)
        self.assertEqual(pay.amount_inr, workflow.total_due(s))

    def test_inspection_result_is_final(self):
        s, insp = self._inspected()
        workflow.record_inspection(self.inspector, insp, "PASS", "")
        with self.assertRaises(WorkflowError):
            workflow.record_inspection(self.inspector, insp, "FAIL", "changed my mind about this one")

    def test_only_inspectors_record_and_only_own(self):
        s, insp = self._inspected()
        for u in (self.officer, self.importer, self.analyst, self.admin):
            with self.assertRaises(PermissionDenied):
                workflow.record_inspection(u, insp, "PASS", "")
        from .factories import make_user
        other = make_user("INSPECTOR")
        workflow.assign_inspection(self.officer, insp, self.inspector)
        with self.assertRaises(PermissionDenied):
            workflow.record_inspection(other, insp, "PASS", "")


class PaymentAndReleaseTests(BaseTestCase):
    def test_full_happy_path(self):
        s = self.to_cleared()
        self.assertEqual(s.status, S.CLEARED)
        self.assertIsNotNone(s.cleared_at)
        pay = s.payments.get()
        self.assertEqual(pay.status, Payment.PaymentStatus.COMPLETED)
        self.assertTrue(pay.gateway_reference.startswith("SANDBOX-"))
        self.assertTrue(pay.receipt_number.startswith("RCPT-"))
        kinds = list(s.events.values_list("kind", flat=True))
        for k in ("FILED", "ML_ANALYSIS", "ASSESSMENT", "PAYMENT", "CLEARED"):
            self.assertIn(k, kinds)
        # ETA feedback loop closed
        eta = MLPredictionLog.objects.get(shipment=s, model_name="CLEARANCE_ETA")
        self.assertIn("actual_days", eta.actual_outcome)

    def test_payment_is_not_trusted_from_client_and_needs_duty_pending(self):
        s = self.file()
        with self.assertRaises(WorkflowError):
            workflow.pay_sandbox(self.importer, s)

    def test_other_org_cannot_pay(self):
        s = self.to_duty_pending()
        from .factories import make_user
        stranger = make_user("IMPORTER")
        with self.assertRaises(PermissionDenied):
            workflow.pay_sandbox(stranger, s)
        self.assertEqual(Payment.objects.filter(shipment=s, status="COMPLETED").count(), 0)

    def test_release_is_an_explicit_officer_action(self):
        s = self.to_duty_pending()
        workflow.pay_sandbox(self.importer, s)
        s.refresh_from_db()
        self.assertEqual(s.status, S.DUTY_PAID)       # paying does not clear
        with self.assertRaises(PermissionDenied):
            workflow.release_shipment(self.importer, s)
        workflow.release_shipment(self.officer, s)
        s.refresh_from_db()
        self.assertEqual(s.status, S.CLEARED)

    def test_assessment_locked_after_payment(self):
        s = self.to_duty_pending()
        workflow.pay_sandbox(self.importer, s)
        with self.assertRaises(WorkflowError):
            workflow.assess_shipment(self.officer, s)


class RiskReviewTests(BaseTestCase):
    def test_false_positive_clears_flag_but_needs_human_notes(self):
        s = self.file(lines=[line(value="1000.00")])
        self.assertTrue(s.fraud_flag)
        with self.assertRaises(PermissionDenied):
            workflow.record_risk_review(self.officer, s, "FALSE_POSITIVE", "I think it is fine really")
        with self.assertRaises(WorkflowError):
            workflow.record_risk_review(self.analyst, s, "FALSE_POSITIVE", "ok")
        workflow.record_risk_review(self.analyst, s, "FALSE_POSITIVE", "Discount explained by a clearance sale invoice.")
        s.refresh_from_db()
        self.assertFalse(s.fraud_flag)
        self.assertEqual(RiskReview.objects.filter(shipment=s).count(), 1)
        # re-screening must not silently re-flag after the analyst's decision
        from customs.services.analysis import analyze_shipment
        analyze_shipment(s.pk)
        s.refresh_from_db()
        self.assertFalse(s.fraud_flag)

    def test_trader_never_sees_internal_events(self):
        s = self.file(lines=[line(value="1000.00")])
        workflow.record_risk_review(self.analyst, s, "ESCALATE_INSPECTION", "Value far below reference; inspect.")
        self.assertTrue(s.events.filter(is_internal=True).exists())
        public = s.events.filter(is_internal=False)
        self.assertFalse(any("risk" in e.message.lower() and "score" in e.message.lower() for e in public))
