"""Small performance report: ML inference latency and request timings / query counts.

    python manage.py benchmark [--n 100] [--json out.json]

Run it against a seeded development database (`seed_demo`). Request timings use
Django's in-process test client (no network, no TLS, single thread), so they
show application cost only; they are not a load test and must not be read as
production capacity numbers.
"""
import json
import statistics
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from customs.ml import clearance_predictor, hs_suggester, risk_model
from customs.models import Shipment, User


def pct(values, p):
    s = sorted(values)
    return s[min(len(s) - 1, int(round(p * (len(s) - 1))))]


def summarize(ms):
    return {"n": len(ms), "mean_ms": round(statistics.mean(ms), 2), "p50_ms": round(pct(ms, .5), 2),
            "p95_ms": round(pct(ms, .95), 2), "max_ms": round(max(ms), 2)}


class Command(BaseCommand):
    help = "ML inference latency and basic request performance report."

    def add_arguments(self, parser):
        parser.add_argument("--n", type=int, default=100)
        parser.add_argument("--json", default=None)

    def timed(self, fn, n):
        out = []
        for _ in range(n):
            t = time.perf_counter()
            fn()
            out.append((time.perf_counter() - t) * 1000)
        return out

    def handle(self, *a, **o):
        n = o["n"]
        ship = Shipment.objects.filter(direction="IMPORT", declarations__isnull=False).select_related("importer_exporter").first()
        if ship is None:
            raise CommandError("No shipments found. Run `manage.py seed_demo` first.")
        report = {"ml": {}, "requests": {}, "note": "In-process, single-threaded, warm caches; application cost only."}

        texts = ["android smartphone 5g", "cotton t-shirt", "surgical instrument set", "wooden dining table", "laptop computer"]
        hs_suggester.suggest_with_meta(texts[0])      # warm the artifact cache
        i = iter(range(10 ** 9))
        report["ml"]["hs_suggest"] = summarize(self.timed(lambda: hs_suggester.suggest_with_meta(texts[next(i) % 5]), n))
        report["ml"]["risk_score"] = summarize(self.timed(lambda: risk_model.score_shipment(ship), n))
        report["ml"]["clearance_eta"] = summarize(self.timed(lambda: clearance_predictor.predict_clearance_days(ship, 0.3), n))

        users = {"officer": User.objects.filter(role="CUSTOMS_OFFICER", is_active=True).first(),
                 "trader": ship.importer_exporter, "admin": User.objects.filter(role="ADMIN", is_active=True).first()}
        pages = [("trader", "/portal/importer/shipments/"), ("trader", f"/portal/shipments/{ship.pk}/"),
                 ("officer", "/portal/officer/queue/"), ("officer", "/portal/officer/"), ("officer", f"/portal/shipments/{ship.pk}/"),
                 ("admin", "/portal/admin/"), ("admin", "/portal/admin/analytics/")]
        for who, url in pages:
            user = users[who]
            if user is None:
                continue
            c = Client()
            c.force_login(user)
            status = c.get(url, HTTP_HOST="localhost").status_code        # warm up
            if status != 200:
                raise CommandError(f"{who} {url} returned {status}; benchmark numbers would be meaningless.")
            with CaptureQueriesContext(connection) as ctx:
                ms = self.timed(lambda: c.get(url, HTTP_HOST="localhost"), max(10, n // 4))
            report["requests"][f"{who} {url}"] = {**summarize(ms), "queries_per_request": round(len(ctx) / len(ms), 1)}

        self.stdout.write(self.style.MIGRATE_HEADING("ML inference latency (ms)"))
        for k, v in report["ml"].items():
            self.stdout.write(f"  {k:<14} mean {v['mean_ms']:>7}  p50 {v['p50_ms']:>7}  p95 {v['p95_ms']:>7}  (n={v['n']})")
        self.stdout.write(self.style.MIGRATE_HEADING("Requests (in-process; ms and DB queries per request)"))
        for k, v in report["requests"].items():
            self.stdout.write(f"  {k:<48} mean {v['mean_ms']:>7}  p95 {v['p95_ms']:>7}  queries {v['queries_per_request']:>5}")
        self.stdout.write(report["note"])
        if o["json"]:
            with open(o["json"], "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)
