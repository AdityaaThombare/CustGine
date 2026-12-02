from django.core.management.base import BaseCommand, CommandError

from customs.db_rules import apply_db_rules, check_db_rules


class Command(BaseCommand):
    help = "(Re)install the PostgreSQL triggers, constraints and views from sql/triggers_and_constraints.sql (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="Only verify that all required objects exist.")

    def handle(self, *args, **options):
        if not options["check"]:
            apply_db_rules()
            self.stdout.write(self.style.SUCCESS("Database rules installed."))
        missing_t, missing_v = check_db_rules()
        if missing_t or missing_v:
            raise CommandError(f"Missing triggers: {missing_t}; missing views: {missing_v}")
        self.stdout.write(self.style.SUCCESS("All required triggers and views are present."))
