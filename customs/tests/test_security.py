"""Security regression tests: production settings, headers/cookies, injection
and XSS probes, redirect safety, hard-coded-secret scan."""
import os
import re
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.urls import reverse

from customs.models import Shipment
from .factories import PASSWORD
from .test_portal import PortalBase

ROOT = Path(settings.BASE_DIR)


def run_settings(env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("SECRET_KEY", "DEBUG", "SECURE_SSL_REDIRECT", "CORS_ALLOWED_ORIGINS")}
    env.update({"DJANGO_SETTINGS_MODULE": "customs_project.settings", "REDIS_URL": ""})
    env.update(env_extra)
    code = ("import customs_project.settings as s, json;"
            "print(json.dumps({'debug': s.DEBUG, 'cors_all': s.CORS_ALLOW_ALL_ORIGINS, 'ssl': s.SECURE_SSL_REDIRECT, "
            "'sess': s.SESSION_COOKIE_SECURE, 'csrf': s.CSRF_COOKIE_SECURE, 'hsts': s.SECURE_HSTS_SECONDS, 'frame': s.X_FRAME_OPTIONS}))")
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)


class ProductionSettingsTests(PortalBase):
    def test_weak_or_missing_secret_key_refuses_to_start(self):
        for key in ("", "short", "placeholder-secret-key-replace-in-production", "django-insecure-" + "x" * 50, "dev-only-" + "x" * 50):
            r = run_settings({"SECRET_KEY": key, "DEBUG": "False"})
            self.assertNotEqual(r.returncode, 0, key)
            self.assertIn("SECRET_KEY", r.stderr)

    def test_strong_key_gives_hardened_defaults(self):
        import json
        r = run_settings({"SECRET_KEY": "k" * 12 + "Zq9" * 12, "DEBUG": "False"})
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual((d["debug"], d["cors_all"], d["ssl"], d["sess"], d["csrf"], d["frame"]), (False, False, True, True, True, "DENY"))
        self.assertGreater(d["hsts"], 0)

    def test_debug_defaults_to_off(self):
        src = (ROOT / "customs_project" / "settings.py").read_text(encoding="utf-8")
        self.assertRegex(src, r'DEBUG = config\("DEBUG", default=False')
        self.assertNotIn("CORS_ALLOW_ALL_ORIGINS = True", src)


class HeadersAndCookies(PortalBase):
    def test_security_headers_and_cookie_flags(self):
        r = self.client.get(reverse("portal:login"))
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r["Referrer-Policy"], "same-origin")
        self.assertEqual(self.client.cookies["csrftoken"]["samesite"], "Lax")
        self.client.post(reverse("portal:login"), {"username": "imp_a", "password": PASSWORD})
        sc = self.client.cookies["sessionid"]
        self.assertTrue(sc["httponly"])
        self.assertEqual(sc["samesite"], "Lax")

    def test_private_pages_are_not_cacheable_by_default_and_downloads_are_attachments(self):
        s = self.to_duty_pending()
        self.login(self.importer)
        d = s.documents.first()
        r = self.client.get(f"/portal/documents/{d.pk}/download/")
        self.assertIn("no-store", r["Cache-Control"])
        self.assertIn("attachment", r["Content-Disposition"])

    def test_uploaded_files_are_not_publicly_addressable(self):
        s = self.to_duty_pending()
        d = s.documents.first()
        with self.assertRaises(ValueError):
            d.file.url
        self.assertFalse(Path(d.file.path).resolve().is_relative_to(Path(settings.STATIC_ROOT).resolve()))
        self.assertEqual(self.client.get("/media/" + d.file.name).status_code, 404)
        self.assertEqual(self.client.get("/static/" + d.file.name).status_code, 404)


class InjectionAndXss(PortalBase):
    def test_sql_injection_probes_are_inert(self):
        s = self.file()
        evil = ["' OR '1'='1", "x'; DROP TABLE customs_shipment; --", "%' UNION SELECT password FROM customs_user --"]
        self.login(self.officer)
        for e in evil:
            for url in ("/portal/officer/all/", "/portal/officer/queue/"):
                r = self.client.get(url, {"q": e, "port": e, "origin": e, "status": e, "sort": e, "risk_min": e, "age": e, "direction": e})
                self.assertEqual(r.status_code, 200)
            self.assertEqual(self.api_get(self.officer, "/api/shipments/", {"search": e, "ordering": e, "port_of_entry": e}).status_code in (200, 400), True)
        self.login(self.admin)
        for e in evil:
            self.assertEqual(self.client.get("/portal/admin/audit/", {"q": e, "table": e, "action": e}).status_code, 200)
        self.assertTrue(Shipment.objects.filter(pk=s.pk).exists())

    def api_get(self, user, url, params):
        from rest_framework.test import APIClient
        c = APIClient()
        tok = c.post("/api/token/", {"username": user.username, "password": PASSWORD}, format="json").json()["access"]
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        return c.get(url, params)

    def test_user_text_is_escaped_everywhere_it_is_shown(self):
        payload = '<script>alert("xss")</script>'
        s = self.file()
        Shipment.objects.filter(pk=s.pk).update(carrier_name=payload)
        from customs.models import ShipmentComment
        ShipmentComment.objects.create(shipment=s, author=self.importer, body=payload)
        for user, url in ((self.importer, f"/portal/shipments/{s.pk}/"), (self.importer, "/portal/importer/shipments/"),
                          (self.officer, f"/portal/shipments/{s.pk}/"), (self.officer, "/portal/officer/all/")):
            self.login(user)
            html = self.client.get(url).content.decode()
            self.assertNotIn(payload, html, url)
        self.login(self.admin)
        self.assertNotIn(payload, self.client.get("/portal/admin/audit/").content.decode())

    def test_login_next_cannot_redirect_off_site(self):
        for target in ("https://evil.example/", "//evil.example/", "javascript:alert(1)"):
            r = self.client.post(reverse("portal:login") + "?next=" + target, {"username": "imp_a", "password": PASSWORD})
            self.assertTrue(r["Location"].startswith("/portal/"), r["Location"])
            self.client.logout()

    def test_notification_redirect_is_local_only(self):
        self.login(self.importer)
        r = self.client.post("/portal/notifications/", {"all": "1", "next": "https://evil.example"})
        self.assertEqual(r["Location"], "/portal/notifications/")


class NoHardCodedSecrets(PortalBase):
    PATTERNS = [r"AKIA[0-9A-Z]{16}", r"-----BEGIN (RSA |EC )?PRIVATE KEY-----", r"(?i)(secret|password|passwd|token)\s*[:=]\s*['\"][A-Za-z0-9/+_\-]{12,}['\"]"]
    ALLOW = ("tests/", "seed_demo.py", ".env.example", "test_", "factories.py")

    def test_source_tree_has_no_embedded_credentials(self):
        hits = []
        for ext in ("*.py", "*.yml", "*.yaml", "*.sh", "*.conf", "*.md", "*.txt", "*.html", "*.js"):
            for p in ROOT.rglob(ext):
                rel = p.relative_to(ROOT).as_posix()
                if any(part in rel for part in (".venv/", "node_modules/", "staticfiles/", "frontend/package", "private_media", ".git/")):
                    continue
                if any(a in rel for a in self.ALLOW):
                    continue
                text = p.read_text(encoding="utf-8", errors="ignore")
                for pat in self.PATTERNS:
                    for m in re.finditer(pat, text):
                        hits.append(f"{rel}: {m.group(0)[:60]}")
        self.assertEqual(hits, [], "possible hard-coded secrets")

    def test_env_file_is_ignored_and_example_has_only_placeholders(self):
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".env", ignore.splitlines())
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("replace-me", example)
        self.assertNotRegex(example, r"(?m)^SECRET_KEY=(?!replace-me).+")
