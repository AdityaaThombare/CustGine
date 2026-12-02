import json

from django.core.management.base import BaseCommand

from customs.ml.training import live_pipeline


class Command(BaseCommand):
    help = (
        "Retrain ML models from live PostgreSQL shipment/outcome records blended "
        "with the anchor dataset, evaluate Champion vs. Challenger on live holdout "
        "rows, and atomically promote if healthy."
    )

    def add_arguments(self, parser):
        parser.add_argument("--model", choices=["all", *live_pipeline.MODELS], default="all")
        parser.add_argument("--out", default=None, help="Target artifact directory (default: ML_ARTIFACTS_DIR).")
        parser.add_argument("--force", action="store_true", help="Promote even if Challenger does not beat Champion.")
        parser.add_argument("--no-promote", action="store_true", help="Train + evaluate in staging without replacing active artifacts.")
        parser.add_argument("--verified-only", action="store_true", help="Train HS model only on officer-verified declarations.")
        parser.add_argument("--live-weight", type=float, default=3.0)

    def handle(self, *args, **o):
        models = live_pipeline.MODELS if o["model"] == "all" else (o["model"],)
        res = live_pipeline.retrain_from_live_db(
            models=models,
            trigger="MANUAL",
            include_unverified_hs=not o["verified_only"],
            out_dir=o["out"],
            promote=not o["no_promote"],
            force=o["force"],
            live_weight=o["live_weight"],
        )
        self.stdout.write(json.dumps(res, indent=2, default=str))
        msg = f"Run #{res['training_run_id']}: promoted={res['promoted']} — {res['notes']}"
        self.stdout.write(self.style.SUCCESS(msg) if res["promoted"] else self.style.WARNING(msg))
