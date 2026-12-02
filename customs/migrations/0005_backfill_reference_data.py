"""Data migration: give every existing trader account an Organization and
seed the Port reference table from ports already used by shipments, so the
upgrade from the original schema loses nothing and breaks no ownership."""
from django.db import migrations

DEFAULT_PORTS = [
    ("JNPT Nhava Sheva", "INNSA", "SEA"),
    ("Chennai Port", "INMAA", "SEA"),
    ("Mundra Port", "INMUN", "SEA"),
    ("Kolkata Port", "INCCU", "SEA"),
    ("Bengaluru Air Cargo", "INBLR", "AIR"),
]
TRADER_ROLES = ("IMPORTER_EXPORTER", "IMPORTER", "EXPORTER")


def forwards(apps, schema_editor):
    User = apps.get_model("customs", "User")
    Organization = apps.get_model("customs", "Organization")
    Port = apps.get_model("customs", "Port")
    Shipment = apps.get_model("customs", "Shipment")

    for user in User.objects.filter(role__in=TRADER_ROLES, organization__isnull=True):
        name = user.organization_name or user.username
        iec = user.iec_code if user.iec_code and not Organization.objects.filter(iec_code=user.iec_code).exists() else None
        org = Organization.objects.create(name=name, iec_code=iec)
        user.organization = org
        user.save(update_fields=["organization"])

    for name, code, ptype in DEFAULT_PORTS:
        Port.objects.get_or_create(name=name, defaults={"code": code, "port_type": ptype})
    used = Shipment.objects.values_list("port_of_entry", flat=True).distinct()
    for name in used:
        if name:
            Port.objects.get_or_create(name=name[:100], defaults={"port_type": "SEA"})


def backwards(apps, schema_editor):
    # Reference rows are additive; nothing to undo safely.
    pass


class Migration(migrations.Migration):
    dependencies = [("customs", "0004_portal_schema")]
    operations = [migrations.RunPython(forwards, backwards)]
