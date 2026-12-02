"""Server-rendered portals: role redirects, page rendering, forms, actions,
registration safety and cross-organisation isolation through the web layer."""
import json

from django.core.cache import cache
from django.urls import reverse

from customs.models import Notification, Shipment, User
from customs.services import workflow
from .factories import PASSWORD, BaseTestCase, line, make_user, pdf

R = User.Role


class PortalBase(BaseTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.stranger = make_user(R.IMPORTER, "stranger")

    def login(self, user):
        self.client.logout()
        self.assertTrue(self.client.login(username=user.username, password=PASSWORD))

    def setUp(self):
        cache.clear()


class AuthTests(PortalBase):
    def test_role_redirects_after_login(self):
        expect = {self.importer: "/portal/importer/", self.exporter: "/portal/exporter/", self.combined: "/portal/importer/",
                  self.officer: "/portal/officer/", self.inspector: "/portal/inspector/", self.analyst: "/portal/analyst/",
                  self.admin: "/portal/admin/"}
        for user, path in expect.items():
            self.client.logout()
            r = self.client.post(reverse("portal:login"), {"username": user.username, "password": PASSWORD})
            self.assertRedirects(r, path, fetch_redirect_response=False, msg_prefix=user.username)

    def test_anonymous_is_sent_to_login(self):
        for url in ("/portal/importer/", "/portal/officer/", "/portal/admin/", "/portal/notifications/"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/accounts/login/", r["Location"])

    def test_wrong_role_gets_403_on_every_other_workspace(self):
        spaces = {"/portal/importer/": (R.IMPORTER, R.IMPORTER_EXPORTER), "/portal/exporter/": (R.EXPORTER, R.IMPORTER_EXPORTER),
                  "/portal/officer/": (R.CUSTOMS_OFFICER,), "/portal/inspector/": (R.INSPECTOR,),
                  "/portal/analyst/": (R.DRI_ANALYST,), "/portal/admin/": (R.ADMIN,)}
        users = {R.IMPORTER: self.importer, R.EXPORTER: self.exporter, R.IMPORTER_EXPORTER: self.combined,
                 R.CUSTOMS_OFFICER: self.officer, R.INSPECTOR: self.inspector, R.DRI_ANALYST: self.analyst, R.ADMIN: self.admin}
        for role, user in users.items():
            self.login(user)
            for url, allowed in spaces.items():
                code = self.client.get(url).status_code
                self.assertEqual(code, 200 if role in allowed else 403, f"{role} -> {url}: {code}")

    def test_lockout_after_repeated_failures(self):
        for _ in range(5):
            self.client.post(reverse("portal:login"), {"username": "imp_a", "password": "wrong"})
        r = self.client.post(reverse("portal:login"), {"username": "imp_a", "password": PASSWORD})
        self.assertEqual(r.status_code, 429)

    def test_suspended_account_and_suspended_org_cannot_sign_in(self):
        u = make_user(R.IMPORTER, "susp")
        u.is_active = False
        u.save()
        self.assertEqual(self.client.post(reverse("portal:login"), {"username": "susp", "password": PASSWORD}).status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        v = make_user(R.IMPORTER, "orgsusp")
        v.organization.is_active = False
        v.organization.save()
        self.client.post(reverse("portal:login"), {"username": "orgsusp", "password": PASSWORD})
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_requires_post(self):
        self.login(self.importer)
        self.assertEqual(self.client.get(reverse("portal:logout")).status_code, 405)
        self.client.post(reverse("portal:logout"))
        self.assertEqual(self.client.get("/portal/importer/").status_code, 302)

    def test_csrf_is_enforced_on_actions(self):
        from django.test import Client
        c = Client(enforce_csrf_checks=True)
        c.login(username="imp_a", password=PASSWORD)
        s = self.file()
        r = c.post(reverse("portal:shipment_action", args=[s.pk, "comment"]), {"body": "hi"})
        self.assertEqual(r.status_code, 403)


class RegistrationTests(PortalBase):
    def data(self, **kw):
        d = {"username": "newtrader", "first_name": "N", "last_name": "T", "email": "n@example.com",
             "password1": "Compl3x-Passw0rd!!", "password2": "Compl3x-Passw0rd!!", "account_type": "IMPORTER",
             "organization_name": "New Trading Co", "iec_code": "ABCDE12345", "phone_number": ""}
        d.update(kw)
        return d

    def test_register_creates_trader_with_organization(self):
        r = self.client.post(reverse("portal:register"), self.data())
        self.assertRedirects(r, "/portal/importer/", fetch_redirect_response=False)
        u = User.objects.get(username="newtrader")
        self.assertEqual(u.role, R.IMPORTER)
        self.assertEqual(u.organization.iec_code, "ABCDE12345")
        self.assertFalse(u.is_staff or u.is_superuser)

    def test_cannot_register_privileged_roles(self):
        for role in ("ADMIN", "CUSTOMS_OFFICER", "INSPECTOR", "DRI_ANALYST", "IMPORTER_EXPORTER"):
            r = self.client.post(reverse("portal:register"), self.data(username=f"x_{role.lower()}", account_type=role, iec_code=f"ZZZZ{len(role):06d}"))
            self.assertEqual(r.status_code, 200, role)
            self.assertFalse(User.objects.filter(username=f"x_{role.lower()}").exists(), role)
        # extra smuggled fields are ignored
        self.client.post(reverse("portal:register"), self.data(username="smuggler", role="ADMIN", is_superuser="on", is_staff="on", iec_code="SMUGGLE001"))
        u = User.objects.get(username="smuggler")
        self.assertEqual((u.role, u.is_staff, u.is_superuser), (R.IMPORTER, False, False))

    def test_iec_must_be_valid_and_unique(self):
        self.assertEqual(self.client.post(reverse("portal:register"), self.data(iec_code="bad")).status_code, 200)
        self.client.post(reverse("portal:register"), self.data())
        self.client.logout()
        r = self.client.post(reverse("portal:register"), self.data(username="other"))
        self.assertContains(r, "already registered")

    def test_weak_password_rejected(self):
        r = self.client.post(reverse("portal:register"), self.data(password1="12345678", password2="12345678"))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.filter(username="newtrader").exists())


class PageRenderingTests(PortalBase):
    """Every page renders (200) for the roles allowed to see it, with realistic data present."""
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

    def build_data(self):
        self.cleared = self.to_cleared()
        self.flagged = self.file(lines=[line(value="1000.00", desc="flagged laptops")])
        self.inspected = self.file(lines=[line(hs="85171200", value="900000", qty="50", desc="smartphones")])
        self.assess_and_route(self.inspected, inspect=True)
        workflow.assign_inspection(self.officer, self.inspected.inspections.get(), self.inspector)
        self.moreinfo = self.file()
        workflow.request_info(self.officer, self.moreinfo, "Please send the packing list again.")
        self.exp = self.file(self.exporter, "EXPORT", port="Chennai Port")
        workflow.record_risk_review(self.analyst, self.flagged, "ESCALATE_INSPECTION", "Price far below reference.")
        workflow.add_comment(self.officer, self.cleared, "internal note", True)

    def test_every_page_renders_for_its_roles(self):
        self.build_data()
        pages = {
            self.importer: ["/portal/importer/", "/portal/importer/shipments/", "/portal/importer/new/", "/portal/notifications/",
                            "/accounts/profile/", f"/portal/shipments/{self.cleared.pk}/", f"/portal/shipments/{self.moreinfo.pk}/",
                            "/portal/importer/shipments/?q=laptop&status=CLEARED&sort=oldest", "/portal/importer/shipments/?export=csv",
                            f"/portal/shipments/{self.cleared.pk}/pdf/summary/", f"/portal/shipments/{self.cleared.pk}/pdf/assessment/",
                            f"/portal/shipments/{self.cleared.pk}/pdf/receipt/"],
            self.exporter: ["/portal/exporter/", "/portal/exporter/shipments/", "/portal/exporter/new/", "/portal/exporter/guide/", f"/portal/shipments/{self.exp.pk}/"],
            self.officer: ["/portal/officer/", "/portal/officer/queue/", "/portal/officer/mine/", "/portal/officer/release/", "/portal/officer/all/",
                           "/portal/officer/queue/?risk_min=0.5&age=1&direction=IMPORT&assigned=none&sort=risk", "/portal/officer/all/?export=csv",
                           f"/portal/shipments/{self.flagged.pk}/", f"/portal/shipments/{self.cleared.pk}/", f"/portal/shipments/{self.inspected.pk}/"],
            self.inspector: ["/portal/inspector/", "/portal/inspector/queue/", "/portal/inspector/history/", f"/portal/shipments/{self.inspected.pk}/"],
            self.analyst: ["/portal/analyst/", "/portal/analyst/queue/", "/portal/analyst/reviewed/", "/portal/analyst/models/", f"/portal/shipments/{self.flagged.pk}/"],
            self.admin: ["/portal/admin/", "/portal/admin/users/", f"/portal/admin/users/{self.officer.pk}/", "/portal/admin/organizations/",
                         "/portal/admin/roles/", "/portal/admin/ports/", "/portal/admin/tariff/", "/portal/admin/tariff/84713010/", "/portal/admin/workload/",
                         "/portal/admin/analytics/", "/portal/admin/settings/", "/portal/admin/audit/", "/portal/admin/audit/?export=csv", "/portal/admin/health/",
                         "/portal/admin/models/", "/portal/admin/reports/", f"/portal/shipments/{self.flagged.pk}/"] +
                        [f"/portal/admin/reports/?kind={k}" for k in ("shipments", "revenue", "inspections", "clearance", "users", "risk")],
        }
        for user, urls in pages.items():
            self.login(user)
            for url in urls:
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200, f"{user.username} {url} -> {r.status_code}")
        # healthz needs no login
        self.client.logout()
        self.assertIn(self.client.get("/healthz").status_code, (200, 503))

    def test_trader_pages_never_expose_risk_information(self):
        self.build_data()
        self.login(self.importer)
        for url in (f"/portal/shipments/{self.flagged.pk}/", "/portal/importer/shipments/", "/portal/importer/"):
            html = self.client.get(url).content.decode().lower()
            for banned in ("risk screening", "high-risk flag", "anomaly", "isolation", "analyst review"):
                self.assertNotIn(banned, html, f"{banned!r} leaked on {url}")
        # internal comments / events are hidden
        html = self.client.get(f"/portal/shipments/{self.cleared.pk}/").content.decode()
        self.assertNotIn("internal note", html)


class IsolationTests(PortalBase):
    def test_other_organization_cannot_see_or_act_on_a_shipment(self):
        s = self.to_duty_pending()
        self.login(self.stranger)
        self.assertEqual(self.client.get(f"/portal/shipments/{s.pk}/").status_code, 404)
        self.assertEqual(self.client.post(f"/portal/shipments/{s.pk}/do/pay/").status_code, 404)
        self.assertEqual(self.client.get(f"/portal/shipments/{s.pk}/pdf/summary/").status_code, 404)
        doc = s.documents.first()
        self.assertEqual(self.client.get(f"/portal/documents/{doc.pk}/download/").status_code, 404)
        self.assertEqual(Shipment.objects.get(pk=s.pk).status, "DUTY_PENDING")

    def test_importer_cannot_see_exports_and_exporter_cannot_see_imports(self):
        imp = self.file()
        exp = self.file(self.exporter, "EXPORT")
        self.login(self.importer)
        self.assertEqual(self.client.get(f"/portal/shipments/{imp.pk}/").status_code, 200)
        self.assertEqual(self.client.get(f"/portal/shipments/{exp.pk}/").status_code, 404)
        self.login(self.exporter)
        self.assertEqual(self.client.get(f"/portal/shipments/{imp.pk}/").status_code, 404)

    def test_colleague_in_same_organization_shares_shipments(self):
        s = self.file()
        colleague = make_user(R.IMPORTER, "colleague", org=self.importer.organization)
        self.login(colleague)
        self.assertEqual(self.client.get(f"/portal/shipments/{s.pk}/").status_code, 200)
        self.assertIn(s.shipment_ref, self.client.get("/portal/importer/shipments/").content.decode())

    def test_combined_account_sees_both_directions(self):
        self.file(self.combined, "IMPORT")
        self.file(self.combined, "EXPORT")
        self.login(self.combined)
        self.assertEqual(self.client.get("/portal/importer/shipments/").status_code, 200)
        self.assertEqual(self.client.get("/portal/exporter/shipments/").status_code, 200)

    def test_inspector_sees_only_shipments_with_their_inspection(self):
        a = self.file()
        b = self.file(lines=[line(hs="85171200", desc="phones", value="900000", qty="50")])
        self.assess_and_route(b, inspect=True)
        workflow.assign_inspection(self.officer, b.inspections.get(), self.inspector)
        self.login(self.inspector)
        self.assertEqual(self.client.get(f"/portal/shipments/{b.pk}/").status_code, 200)
        self.assertEqual(self.client.get(f"/portal/shipments/{a.pk}/").status_code, 404)

    def test_suspended_org_loses_access_to_its_records(self):
        s = self.file()
        self.login(self.importer)
        org = self.importer.organization
        org.is_active = False
        org.save()
        self.assertEqual(self.client.get(f"/portal/shipments/{s.pk}/").status_code, 404)
        org.is_active = True
        org.save()


class WebFlowTests(PortalBase):
    def test_importer_files_a_shipment_through_the_form(self):
        self.login(self.importer)
        data = {"carrier_name": "Maersk", "port_of_entry": "JNPT Nhava Sheva", "origin_country": "Japan",
                "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "1", "lines-MAX_NUM_FORMS": "20",
                "lines-0-product_description": "business laptop computers", "lines-0-hs_code": "84713010",
                "lines-0-declared_value_inr": "450000", "lines-0-quantity": "10", "lines-0-unit": "units"}
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post("/portal/importer/new/", data)
        s = Shipment.objects.latest("pk")
        self.assertRedirects(r, f"/portal/shipments/{s.pk}/", fetch_redirect_response=False)
        self.assertEqual((s.importer_exporter, s.direction, s.status), (self.importer, "IMPORT", "UNDER_ASSESSMENT"))
        self.assertIsNotNone(s.risk_score)

    def test_form_validation_errors_are_human_readable(self):
        self.login(self.importer)
        data = {"carrier_name": "", "port_of_entry": "Atlantis", "origin_country": "", "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0",
                "lines-MIN_NUM_FORMS": "1", "lines-MAX_NUM_FORMS": "20", "lines-0-product_description": "x", "lines-0-hs_code": "00000000",
                "lines-0-declared_value_inr": "-5", "lines-0-quantity": "0", "lines-0-unit": "u"}
        r = self.client.post("/portal/importer/new/", data)
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "Not found in the tariff reference", status_code=400)
        self.assertEqual(Shipment.objects.count(), 0)

    def test_icd_tughlakabad_is_not_offered_or_accepted(self):
        from customs.models import Port
        self.assertFalse(Port.objects.filter(name="ICD Tughlakabad").exists())
        self.login(self.importer)
        self.assertNotIn("ICD Tughlakabad", self.client.get("/portal/importer/new/").content.decode())
        with self.assertRaises(workflow.WorkflowError):
            workflow.file_shipment(self.importer, direction="IMPORT", carrier_name="x", port_of_entry="ICD Tughlakabad",
                                   origin_country="Japan", lines=[line()])

    def test_country_choices_are_limited_and_enforced(self):
        self.login(self.importer)
        html = self.client.get("/portal/importer/new/").content.decode()
        for c in ("Japan", "USA", "South Korea"):
            self.assertIn(f'<option value="{c}"', html)
        self.assertNotIn('<option value="China"', html)
        data = {"carrier_name": "M", "port_of_entry": "JNPT Nhava Sheva", "origin_country": "China", "lines-TOTAL_FORMS": "1",
                "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "1", "lines-MAX_NUM_FORMS": "20", "lines-0-product_description": "laptops",
                "lines-0-hs_code": "84713010", "lines-0-declared_value_inr": "450000", "lines-0-quantity": "10", "lines-0-unit": "units"}
        self.assertEqual(self.client.post("/portal/importer/new/", data).status_code, 400)
        self.assertEqual(Shipment.objects.count(), 0)

    def test_exporter_cannot_file_an_import_by_posting_to_the_importer_form(self):
        self.login(self.exporter)
        self.assertEqual(self.client.post("/portal/importer/new/", {}).status_code, 403)

    def test_importer_end_to_end_with_officer_and_inspector_via_web(self):
        s = self.file()
        self.login(self.importer)
        for t in ("COMMERCIAL_INVOICE", "PACKING_LIST", "BILL_OF_LADING"):
            r = self.client.post(f"/portal/shipments/{s.pk}/do/upload/", {"doc_type": t, "file": pdf(f"{t}.pdf")})
            self.assertEqual(r.status_code, 302)
        self.assertEqual(s.documents.count(), 3)
        self.login(self.officer)
        self.client.post(f"/portal/shipments/{s.pk}/do/assess/", {"remarks": "ok"})
        self.client.post(f"/portal/shipments/{s.pk}/do/route/", {})
        s.refresh_from_db()
        self.assertEqual(s.status, "DUTY_PENDING")
        self.login(self.importer)
        self.client.post(f"/portal/shipments/{s.pk}/do/pay/")
        self.login(self.officer)
        self.client.post(f"/portal/shipments/{s.pk}/do/release/")
        s.refresh_from_db()
        self.assertEqual(s.status, "CLEARED")
        self.assertTrue(Notification.objects.filter(user=self.importer, title__icontains="cleared").exists())

    def test_only_the_right_role_can_use_each_action(self):
        s = self.file()
        attempts = [(self.importer, "assess"), (self.importer, "release"), (self.importer, "reject"), (self.analyst, "assess"),
                    (self.inspector, "release"), (self.officer, "pay"), (self.admin, "assess")]
        for user, name in attempts:
            self.login(user)
            self.client.post(f"/portal/shipments/{s.pk}/do/{name}/", {"reason": "because I said so", "message": "x"})
            s.refresh_from_db()
            self.assertEqual(s.status, "UNDER_ASSESSMENT", f"{user.username} did {name}")
            self.assertFalse(s.declarations.filter(duty_assessment__isnull=False).exists(), f"{user.username} {name}")

    def test_notifications_page_marks_read(self):
        s = self.file()
        n = Notification.objects.filter(user=self.officer).first()
        self.login(self.officer)
        self.client.post("/portal/notifications/", {"id": n.pk})
        n.refresh_from_db()
        self.assertTrue(n.is_read)
        other = Notification.objects.filter(user=self.officer2).first()
        self.client.post("/portal/notifications/", {"id": other.pk})   # someone else's notification
        other.refresh_from_db()
        self.assertFalse(other.is_read)

    def test_hs_suggest_api_returns_db_linked_codes(self):
        self.login(self.importer)
        r = self.client.post("/portal/api/hs-suggest/", json.dumps({"description": "5g android smartphone"}), content_type="application/json")
        d = r.json()
        self.assertEqual(d["suggestions"][0]["hs_code"], "85171200")
        from customs.models import HSCode
        self.assertTrue(all(HSCode.objects.filter(pk=s["hs_code"]).exists() for s in d["suggestions"]))
        self.assertIn("decision support", d["note"].lower())
        self.login(self.inspector)
        self.assertEqual(self.client.post("/portal/api/hs-suggest/", "{}", content_type="application/json").status_code, 403)

    def test_csv_export_neutralises_formula_injection(self):
        s = self.file()
        Shipment.objects.filter(pk=s.pk).update(carrier_name="=HYPERLINK(\"http://evil\")")
        self.login(self.importer)
        body = self.client.get("/portal/importer/shipments/?export=csv").content.decode()
        self.assertIn("'=HYPERLINK", body)

    def test_admin_actions_user_management(self):
        self.login(self.admin)
        r = self.client.post("/portal/admin/users/", {"username": "newofficer", "first_name": "N", "last_name": "O", "email": "o@example.com",
                                                      "password1": "Compl3x-Passw0rd!!", "password2": "Compl3x-Passw0rd!!", "role": "CUSTOMS_OFFICER"})
        self.assertEqual(r.status_code, 302)
        o = User.objects.get(username="newofficer")
        self.assertEqual(o.role, R.CUSTOMS_OFFICER)
        # cannot suspend or demote yourself
        r = self.client.post(f"/portal/admin/users/{self.admin.pk}/", {"first_name": "", "last_name": "", "email": "", "role": "IMPORTER", "is_active": "on"})
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, R.ADMIN)
        # suspend an importer: they can no longer sign in
        self.client.post(f"/portal/admin/users/{self.importer.pk}/", {"first_name": "", "last_name": "", "email": "", "role": "IMPORTER",
                                                                     "organization": self.importer.organization_id})
        self.importer.refresh_from_db()
        self.assertFalse(self.importer.is_active)

    def test_admin_settings_are_validated_and_audited(self):
        from customs.models import AuditLog
        self.login(self.admin)
        self.client.post("/portal/admin/settings/", {"key": "RISK_SCORE_INSPECTION_THRESHOLD", "value": "5"})
        from customs.services.config import get_setting
        self.assertNotEqual(get_setting("RISK_SCORE_INSPECTION_THRESHOLD"), 5.0)
        self.client.post("/portal/admin/settings/", {"key": "RISK_SCORE_INSPECTION_THRESHOLD", "value": "0.8"})
        self.assertEqual(get_setting("RISK_SCORE_INSPECTION_THRESHOLD"), 0.8)
        row = AuditLog.objects.filter(table_name="customs_systemsetting", changed_by="admin_a").first()
        self.assertIsNotNone(row)
        self.login(self.officer)
        self.assertEqual(self.client.post("/portal/admin/settings/", {"key": "RISK_SCORE_INSPECTION_THRESHOLD", "value": "0.1"}).status_code, 403)
        self.assertEqual(get_setting("RISK_SCORE_INSPECTION_THRESHOLD"), 0.8)

    def test_document_upload_validation_via_web(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        s = self.file()
        self.login(self.importer)
        bad = [SimpleUploadedFile("evil.exe", b"MZ\x90\x00", content_type="application/octet-stream"),
               SimpleUploadedFile("fake.pdf", b"not really a pdf", content_type="application/pdf"),
               SimpleUploadedFile("empty.pdf", b"", content_type="application/pdf"),
               SimpleUploadedFile("mismatch.png", b"%PDF-1.4 hi", content_type="image/png")]
        for f in bad:
            self.client.post(f"/portal/shipments/{s.pk}/do/upload/", {"doc_type": "OTHER", "file": f})
        self.assertEqual(s.documents.count(), 0)
        self.client.post(f"/portal/shipments/{s.pk}/do/upload/", {"doc_type": "OTHER", "file": pdf("../../etc/passwd.pdf")})
        d = s.documents.get()
        self.assertNotIn("..", d.original_filename)
        self.assertNotIn("passwd", d.file.name)        # stored under a generated name
        self.assertTrue(d.file.name.startswith(f"shipments/{s.pk}/"))
        # versioning
        self.client.post(f"/portal/shipments/{s.pk}/do/upload/", {"doc_type": "OTHER", "file": pdf("v2.pdf")})
        self.assertEqual(sorted(s.documents.values_list("version", "is_current")), [(1, False), (2, True)])
        r = self.client.get(f"/portal/documents/{d.pk}/download/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")


class QueryCountTests(PortalBase):
    """List pages must not issue one query per row (N+1)."""

    def count(self, user, url):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.login(user)
        self.client.get(url)       # warm: session/ContentType caches
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.client.get(url).status_code, 200)
        return len(ctx)

    def test_list_pages_use_a_constant_number_of_queries(self):
        self.file(lines=[line(value="1000.00")])      # at least one flagged row so every list issues its page query
        self.file()
        urls = [(self.importer, "/portal/importer/shipments/"), (self.officer, "/portal/officer/queue/"),
                (self.officer, "/portal/officer/all/"), (self.analyst, "/portal/analyst/queue/"), (self.admin, "/portal/admin/workload/")]
        before = {u: self.count(user, u) for user, u in urls}
        for _ in range(6):
            self.file(lines=[line(value="1000.00")])
        after = {u: self.count(user, u) for user, u in urls}
        self.assertEqual(before, after, "query count grew with the number of rows (N+1)")
