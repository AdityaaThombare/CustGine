"""REST API (JWT): object-level isolation, role gating, mass-assignment safety."""
from decimal import Decimal

from rest_framework.test import APIClient

from customs.models import AuditLog, DutyAssessment, Payment, Shipment, User
from customs.services import workflow
from .factories import PASSWORD, BaseTestCase, line, make_user, pdf

R = User.Role


class ApiBase(BaseTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.stranger = make_user(R.IMPORTER, "stranger_api")

    def api(self, user=None):
        c = APIClient()
        if user is not None:
            tok = c.post("/api/token/", {"username": user.username, "password": PASSWORD}, format="json").json()["access"]
            c.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        return c


class AuthenticationTests(ApiBase):
    def test_everything_requires_a_token(self):
        c = self.api()
        for url in ("/api/shipments/", "/api/declarations/", "/api/payments/", "/api/inspections/", "/api/documents/", "/api/notifications/",
                    "/api/statistics/shipments/", "/api/analytics/clearance_time_by_port/", "/api/audit-logs/", "/api/profile/", "/api/hs-codes/"):
            self.assertEqual(c.get(url).status_code, 401, url)

    def test_token_flow_and_profile(self):
        c = self.api(self.importer)
        self.assertEqual(c.get("/api/profile/").json()["username"], "imp_a")


class ObjectLevelIsolation(ApiBase):
    def test_changing_the_id_never_reveals_another_organizations_data(self):
        s = self.to_duty_pending()
        decl = s.declarations.get()
        pay = s.payments.get()
        doc = s.documents.first()
        a = self.api(self.stranger)
        for url in (f"/api/shipments/{s.pk}/", f"/api/shipments/{s.pk}/timeline/", f"/api/shipments/{s.pk}/comments/", f"/api/shipments/{s.pk}/documents/",
                    f"/api/declarations/{decl.pk}/", f"/api/duty-assessments/{decl.duty_assessment.pk}/", f"/api/payments/{pay.pk}/",
                    f"/api/documents/{doc.pk}/", f"/api/documents/{doc.pk}/download/"):
            self.assertEqual(a.get(url).status_code, 404, url)
        for url in (f"/api/shipments/{s.pk}/pay/", f"/api/payments/{pay.pk}/mark_completed/", f"/api/shipments/{s.pk}/respond_info/"):
            self.assertEqual(a.post(url, {"message": "x"}, format="json").status_code, 404, url)
        self.assertEqual(a.patch(f"/api/shipments/{s.pk}/", {"carrier_name": "hijack"}, format="json").status_code, 404)
        self.assertEqual(a.get("/api/shipments/").json()["count"], 0)
        self.assertEqual(Payment.objects.filter(shipment=s, status="COMPLETED").count(), 0)

    def test_list_endpoints_are_scoped(self):
        mine = self.file()
        other = self.file(self.stranger)
        ids = [r["id"] for r in self.api(self.importer).get("/api/shipments/").json()["results"]]
        self.assertEqual(ids, [mine.pk])
        self.assertEqual(self.api(self.stranger).get("/api/statistics/shipments/").json()["total"], 1)
        self.assertEqual(self.api(self.officer).get("/api/statistics/shipments/").json()["total"], 2)

    def test_post_declaration_to_someone_elses_shipment_is_refused(self):
        s = self.file()
        r = self.api(self.stranger).post("/api/declarations/", {"shipment": s.pk, "hs_code": "84713010", "product_description": "extra",
                                                                  "declared_value_inr": "10", "quantity": "1"}, format="json")
        self.assertIn(r.status_code, (400, 403, 404))
        self.assertEqual(s.declarations.count(), 1)


class RoleGating(ApiBase):
    def test_trader_cannot_use_staff_actions(self):
        s = self.file()
        c = self.api(self.importer)
        for name in ("assess", "route", "release", "reject", "request_info", "risk_review", "assign", "order_inspection", "reclassify"):
            self.assertEqual(c.post(f"/api/shipments/{s.pk}/{name}/", {}, format="json").status_code, 403, name)
        s.refresh_from_db()
        self.assertEqual(s.status, "UNDER_ASSESSMENT")

    def test_staff_cannot_use_trader_actions(self):
        s = self.file()
        for user in (self.officer, self.inspector, self.analyst, self.admin):
            c = self.api(user)
            self.assertEqual(c.post(f"/api/shipments/{s.pk}/pay/", format="json").status_code, 403, user.username)
            self.assertEqual(c.post("/api/shipments/", {"direction": "IMPORT", "carrier_name": "x", "port_of_entry": "p", "origin_country": "o"}, format="json").status_code, 403)

    def test_only_officers_assess_and_amounts_cannot_be_supplied(self):
        s = self.file()
        self.upload_required_docs(s)
        for user in (self.analyst, self.inspector, self.admin, self.importer):
            self.assertEqual(self.api(user).post(f"/api/shipments/{s.pk}/assess/", {}, format="json").status_code, 403)
        c = self.api(self.officer)
        # unknown extra fields (duty/igst/total) are ignored; the DB computes the amounts
        r = c.post(f"/api/shipments/{s.pk}/assess/", {"duty_amount_inr": "1.00", "igst_amount_inr": "1.00", "remarks": "x"}, format="json")
        self.assertEqual(r.status_code, 200)
        a = DutyAssessment.objects.get(declaration__shipment=s)
        self.assertEqual(a.igst_amount_inr, Decimal("90000.00"))     # 18% of 500,000
        self.assertEqual(a.assessed_by, self.officer)

    def test_no_direct_assessment_inspection_or_payment_writes(self):
        s = self.file()
        c = self.api(self.officer)
        for url in ("/api/duty-assessments/", "/api/inspections/", "/api/payments/"):
            self.assertEqual(c.post(url, {}, format="json").status_code, 405, url)
        d = s.declarations.get()
        self.assertEqual(self.api(self.officer).patch(f"/api/declarations/{d.pk}/", {"declared_value_inr": "1"}, format="json").status_code, 403)

    def test_analytics_audit_and_ml_logs_are_restricted(self):
        for user in (self.importer, self.exporter, self.officer, self.inspector):
            c = self.api(user)
            self.assertEqual(c.get("/api/analytics/model_accuracy/").status_code, 403, user.username)
            self.assertEqual(c.get("/api/audit-logs/").status_code, 403, user.username)
            self.assertEqual(c.get("/api/ml-prediction-logs/").status_code, 403, user.username)
        for user in (self.analyst, self.admin):
            c = self.api(user)
            self.assertEqual(c.get("/api/analytics/model_accuracy/").status_code, 200)
            self.assertEqual(c.get("/api/ml-prediction-logs/").status_code, 200)
        self.assertEqual(self.api(self.admin).get("/api/audit-logs/").status_code, 200)
        self.assertEqual(self.api(self.analyst).get("/api/audit-logs/").status_code, 403)
        self.assertEqual(self.api(self.importer).get("/api/statistics/risk/").status_code, 403)


class MassAssignmentAndFieldExposure(ApiBase):
    def test_client_cannot_set_owner_status_or_ml_fields(self):
        c = self.api(self.importer)
        r = c.post("/api/shipments/", {"direction": "IMPORT", "carrier_name": "X", "port_of_entry": "Chennai Port", "origin_country": "Japan",
                                       "status": "CLEARED", "risk_score": 0.0, "fraud_flag": False, "importer_exporter": self.stranger.pk,
                                       "assigned_officer": self.officer.pk}, format="json")
        self.assertEqual(r.status_code, 201)
        s = Shipment.objects.get(pk=r.json()["id"])
        self.assertEqual((s.importer_exporter, s.status, s.risk_score, s.assigned_officer), (self.importer, "FILED", None, None))
        r = c.patch(f"/api/shipments/{s.pk}/", {"status": "CLEARED", "risk_score": 0.1, "carrier_name": "Renamed"}, format="json")
        s.refresh_from_db()
        self.assertEqual((s.status, s.carrier_name, s.risk_score), ("FILED", "Renamed", None))

    def test_importer_direction_is_enforced_on_create(self):
        r = self.api(self.importer).post("/api/shipments/", {"direction": "EXPORT", "carrier_name": "X", "port_of_entry": "Chennai Port", "origin_country": "Japan"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_trader_responses_hide_risk_and_findings(self):
        s = self.file(lines=[line(value="1000.00")])
        workflow.record_risk_review(self.analyst, s, "ESCALATE_INSPECTION", "Price far below reference value.")
        body = self.api(self.importer).get(f"/api/shipments/{s.pk}/").json()
        for k in ("risk_score", "fraud_flag", "risk_reasons", "assigned_officer", "importer_exporter"):
            self.assertNotIn(k, body)
        self.assertIn("predicted_clearance_days", body)
        lst = self.api(self.importer).get("/api/shipments/").json()["results"][0]
        self.assertNotIn("risk_score", lst)
        staff = self.api(self.officer).get(f"/api/shipments/{s.pk}/").json()
        self.assertTrue(staff["fraud_flag"])
        # filtering by the flag must not leak it to traders
        self.assertEqual(self.api(self.importer).get("/api/shipments/?fraud_flag=true").json()["count"], 1)
        self.assertEqual(self.api(self.importer).get("/api/shipments/?fraud_flag=false").json()["count"], 1)
        events = self.api(self.importer).get(f"/api/shipments/{s.pk}/timeline/").json()
        self.assertFalse(any(e["is_internal"] for e in events))

    def test_profile_cannot_escalate_privileges(self):
        c = self.api(self.importer)
        c.patch("/api/profile/", {"role": "ADMIN", "is_superuser": True, "is_staff": True, "identity_verified": True, "first_name": "Ok"}, format="json")
        self.importer.refresh_from_db()
        self.assertEqual((self.importer.role, self.importer.is_superuser, self.importer.is_staff, self.importer.identity_verified, self.importer.first_name),
                         (R.IMPORTER, False, False, False, "Ok"))
        self.assertEqual(c.patch("/api/profile/", {"iec_code": "short"}, format="json").status_code, 400)

    def test_trader_inspection_view_has_no_findings(self):
        s = self.file()
        self.assess_and_route(s, inspect=True)
        insp = s.inspections.get()
        workflow.assign_inspection(self.officer, insp, self.inspector)
        workflow.record_inspection(self.inspector, insp, "PASS", "internal findings text")
        body = self.api(self.importer).get(f"/api/inspections/{insp.pk}/").json()
        self.assertNotIn("notes", body)
        self.assertNotIn("inspector", body)
        self.assertIn("notes", self.api(self.officer).get(f"/api/inspections/{insp.pk}/").json())


class WorkflowThroughApi(ApiBase):
    def test_full_lifecycle_and_sandbox_payment(self):
        t, o = self.api(self.importer), self.api(self.officer)
        with self.captureOnCommitCallbacks(execute=True):
            sid = t.post("/api/shipments/", {"direction": "IMPORT", "carrier_name": "X", "port_of_entry": "Chennai Port", "origin_country": "Japan"}, format="json").json()["id"]
            self.assertEqual(t.post("/api/declarations/", {"shipment": sid, "hs_code": "84713010", "product_description": "business laptop computers",
                                                            "declared_value_inr": "450000", "quantity": "10"}, format="json").status_code, 201)
        s = Shipment.objects.get(pk=sid)
        self.assertEqual(s.status, "UNDER_ASSESSMENT")
        self.assertTrue(s.declarations.get().suggested_hs_code)           # monitored server-side, not client-supplied
        for dt in ("COMMERCIAL_INVOICE", "PACKING_LIST", "BILL_OF_LADING"):
            r = t.post(f"/api/shipments/{sid}/documents/", {"doc_type": dt, "file": pdf(f"{dt}.pdf")}, format="multipart")
            self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(o.post(f"/api/shipments/{sid}/assess/", {}, format="json").status_code, 200)
        self.assertEqual(o.post(f"/api/shipments/{sid}/route/", {}, format="json").status_code, 200)
        # a payment amount supplied by the client is not accepted; the endpoint has no body
        r = t.post(f"/api/shipments/{sid}/pay/", {"amount_inr": "1", "gateway_reference": "FAKE"}, format="json")
        self.assertEqual(r.status_code, 200)
        pay = Payment.objects.get(shipment=s)
        self.assertTrue(pay.gateway_reference.startswith("SANDBOX-"))
        self.assertEqual(pay.amount_inr, workflow.total_due(s))
        self.assertTrue(r.json()["is_sandbox"])
        self.assertEqual(t.post(f"/api/shipments/{sid}/release/", format="json").status_code, 403)
        self.assertEqual(o.post(f"/api/shipments/{sid}/release/", format="json").status_code, 200)
        s.refresh_from_db()
        self.assertEqual(s.status, "CLEARED")

    def test_workflow_errors_are_clean_400s(self):
        s = self.file()
        r = self.api(self.officer).post(f"/api/shipments/{s.pk}/route/", {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Assess every declaration", r.json()["detail"])

    def test_audit_log_records_the_jwt_user(self):
        s = self.file()
        self.api(self.officer).post(f"/api/shipments/{s.pk}/assess/", {}, format="json")
        row = AuditLog.objects.filter(table_name="customs_dutyassessment", action="INSERT").first()
        self.assertEqual(row.changed_by, "officer_a")

    def test_document_api_upload_rules(self):
        s = self.file()
        c = self.api(self.importer)
        r = c.post(f"/api/shipments/{s.pk}/documents/", {"doc_type": "OTHER", "file": pdf("x.pdf", b"MZ not a pdf")}, format="multipart")
        self.assertEqual(r.status_code, 400)
        r = c.post(f"/api/shipments/{s.pk}/documents/", {"doc_type": "INSPECTION_EVIDENCE", "file": pdf()}, format="multipart")
        self.assertEqual(r.status_code, 403)       # traders cannot plant staff-only evidence
        r = c.post(f"/api/shipments/{s.pk}/documents/", {"doc_type": "OTHER", "file": pdf()}, format="multipart")
        self.assertEqual(r.status_code, 201)
        d = r.json()
        self.assertEqual(c.get(f"/api/documents/{d['id']}/download/").status_code, 200)
        self.assertNotIn("file", d)                 # storage path never exposed


class CountryRestrictionApi(ApiBase):
    def test_only_configured_countries_are_accepted(self):
        c = self.api(self.importer)
        base = {"direction": "IMPORT", "carrier_name": "X", "port_of_entry": "Chennai Port"}
        for ok in ("Japan", "usa", " South Korea "):
            r = c.post("/api/shipments/", {**base, "origin_country": ok}, format="json")
            self.assertEqual(r.status_code, 201, ok)
        self.assertEqual(Shipment.objects.filter(origin_country__in=["Japan", "USA", "South Korea"]).count(), 3)   # canonical spelling stored
        for bad in ("China", "Germany", "", "Japanese"):
            self.assertEqual(c.post("/api/shipments/", {**base, "origin_country": bad}, format="json").status_code, 400, bad)
        sid = Shipment.objects.first().pk
        self.assertEqual(c.patch(f"/api/shipments/{sid}/", {"origin_country": "France"}, format="json").status_code, 400)
