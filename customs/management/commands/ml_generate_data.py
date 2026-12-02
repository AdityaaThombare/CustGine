from django.core.management.base import BaseCommand

from customs.ml.training import dataset as ds


class Command(BaseCommand):
    help = "Generate the SYNTHETIC training dataset (deterministic for a given seed)."

    def add_arguments(self, parser):
        parser.add_argument("--rows", type=int, default=12000)
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument("--out", default=str(ds.DEFAULT_DATA_PATH))

    def handle(self, *args, **o):
        df, prov = ds.generate_dataset(o["out"], o["rows"], o["seed"])
        self.stdout.write(self.style.SUCCESS(
            f"Wrote {len(df)} synthetic rows to {o['out']} (fraud rate {prov['fraud_rate']:.1%}, sha256 {prov['sha256'][:12]}...)"))
