from django.apps import AppConfig


class CustomsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "customs"
    verbose_name = "Customs & Trade Clearance"

    def ready(self):
        # Registers post_save/pre_save signal receivers (ML risk scoring,
        # workflow side-effects). Imported here so Django's app registry is
        # fully loaded before signal handlers reference models.
        import customs.signals  # noqa: F401
