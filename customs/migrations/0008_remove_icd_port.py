"""Remove "ICD Tughlakabad" from the list of selectable ports.

Existing shipments keep their stored port name (Shipment.port_of_entry is plain text), so history is unaffected;
the port simply can no longer be chosen for new filings. Re-add it in the admin portal if ever needed."""
from django.db import migrations


def forwards(apps, schema_editor):
    apps.get_model("customs", "Port").objects.filter(name="ICD Tughlakabad").delete()


class Migration(migrations.Migration):
    dependencies = [("customs", "0007_auditlog_ordering")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
