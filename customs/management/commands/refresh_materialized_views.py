from django.core.management.base import BaseCommand

from customs.db_rules import refresh_materialized_views


class Command(BaseCommand):
    help = "Refresh the analytics materialized views (CONCURRENTLY, so readers are never blocked)."

    def add_arguments(self, parser):
        parser.add_argument("--blocking", action="store_true", help="Use a plain (locking) refresh instead of CONCURRENTLY.")

    def handle(self, *args, **options):
        timings = refresh_materialized_views(concurrently=False if options["blocking"] else None)
        for name, secs in timings.items():
            self.stdout.write(f"  {name:<36} {secs * 1000:8.1f} ms")
        self.stdout.write(self.style.SUCCESS(f"Refreshed {len(timings)} materialized views."))
