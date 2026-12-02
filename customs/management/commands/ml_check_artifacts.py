from django.core.management.base import BaseCommand, CommandError

from customs.ml import health


class Command(BaseCommand):
    help = "Check that every ML artifact loads, matches the code's schema/feature order and can predict. Exit code 1 on any problem (use before deploying)."

    def handle(self, *args, **o):
        failed = 0
        for r in health.check_all():
            if r["ok"]:
                self.stdout.write(self.style.SUCCESS(f"  OK   {r['kind']:<10} {r['version']}"))
            else:
                failed += 1
                self.stdout.write(self.style.ERROR(f"  FAIL {r['kind']:<10} {'; '.join(r['problems'])}"))
        if failed:
            raise CommandError(f"{failed} artifact(s) unusable - the app will run on documented fallbacks until retrained.")
