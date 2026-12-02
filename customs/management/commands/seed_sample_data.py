"""Kept for backward compatibility: delegates to `seed_demo`."""
from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Deprecated alias for `seed_demo` (deterministic, idempotent demo data)."

    def add_arguments(self, parser):
        parser.add_argument("--password", default=None)
        parser.add_argument("--reset-passwords", action="store_true")
        parser.add_argument("--force", action="store_true")

    def handle(self, *args, **options):
        call_command("seed_demo", **{k: v for k, v in options.items() if k in ("password", "reset_passwords", "force")})
