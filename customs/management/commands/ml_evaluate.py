from django.core.management.base import BaseCommand, CommandError

from customs.ml.training import dataset as ds
from customs.ml.training import pipeline


class Command(BaseCommand):
    help = "Re-score the deployed artifacts on the held-out test split and compare with the stored reports (reproducibility check)."

    def add_arguments(self, parser):
        parser.add_argument("--data", default=str(ds.DEFAULT_DATA_PATH))

    def handle(self, *args, **o):
        measured = pipeline.evaluate_artifacts(o["data"])
        if not measured:
            raise CommandError("No artifacts found. Run `manage.py ml_train` first.")
        bad = 0
        for kind, name, value, stored, ok in pipeline.compare_with_reports(measured):
            flag = "OK " if ok else "DIFF"
            bad += 0 if ok else 1
            self.stdout.write(f"  [{flag}] {kind}.{name}: measured={value:.6f} stored={stored if stored is None else format(stored, '.6f')}")
        if bad:
            raise CommandError(f"{bad} metric(s) differ from the stored report - artifacts and reports are out of sync.")
        self.stdout.write(self.style.SUCCESS("Deployed artifacts reproduce the stored report metrics."))
