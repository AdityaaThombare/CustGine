from django.core.management.base import BaseCommand

from customs.ml.training import dataset as ds
from customs.ml.training import pipeline


class Command(BaseCommand):
    help = ("Train + evaluate the ML models on the held-out split and write versioned artifacts and "
            "reports (JSON + Markdown) to the artifact directory. Deployment is an explicit, manual "
            "step: nothing here retrains automatically.")

    def add_arguments(self, parser):
        parser.add_argument("--model", choices=["all", *pipeline.MODELS], default="all")
        parser.add_argument("--data", default=str(ds.DEFAULT_DATA_PATH))
        parser.add_argument("--out", default=None, help="Output directory (default: ML_ARTIFACTS_DIR).")
        parser.add_argument("--seed", type=int, default=ds.SPLIT_SEED)

    def handle(self, *args, **o):
        models = pipeline.MODELS if o["model"] == "all" else (o["model"],)
        reports = pipeline.run(models, data_path=o["data"], out_dir=o["out"], seed=o["seed"],
                               log=lambda m: self.stdout.write(m))
        for kind, rep in reports.items():
            if kind == "hs":
                t = rep["test"]
                self.stdout.write(f"  hs        top1={t['top1']:.3f} top3={t['top3']:.3f} top5={t['top5']:.3f} (chosen: {rep['chosen']})")
            elif kind == "risk":
                i = rep["isolation_forest"]
                self.stdout.write(f"  risk      ROC-AUC={i['roc_auc']:.3f} PR-AUC={i['pr_auc']:.3f} recall@top10%={i['recall_at_top10pct']:.3f} threshold={rep['recommended_threshold']:.3f}")
            else:
                t = rep["test"]
                self.stdout.write(f"  clearance MAE={t['mae']:.2f}d RMSE={t['rmse']:.2f}d R2={t['r2']:.3f}")
        self.stdout.write(self.style.SUCCESS("Done. All metrics are on SYNTHETIC data."))
