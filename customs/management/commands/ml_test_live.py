import json
import sys

from django.core.management.base import BaseCommand, CommandError

from customs.ml.training import live_pipeline


class Command(BaseCommand):
    help = "Evaluate active ML models against live PostgreSQL data (not static CSVs), or test an immediate live input JSON."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=None, help="Only evaluate shipments from the last N days.")
        parser.add_argument("--port", default=None)
        parser.add_argument("--direction", choices=["IMPORT", "EXPORT"], default=None)
        parser.add_argument("--limit", type=int, default=500)
        parser.add_argument("--record", action="store_true", help="Persist this live evaluation as an MLTrainingRun row.")
        parser.add_argument("--input-json", default=None, help="JSON payload for immediate single-input scoring.")

    def handle(self, *args, **o):
        if o["input_json"]:
            raw = sys.stdin.read() if o["input_json"] == "-" else o["input_json"]
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise CommandError(f"Invalid --input-json: {exc}") from exc
            out = live_pipeline.test_live_input(payload)
        else:
            out = live_pipeline.evaluate_live_data(
                days=o["days"], port=o["port"], direction=o["direction"],
                limit=o["limit"], record=o["record"],
            )
        self.stdout.write(json.dumps(out, indent=2, default=str))
