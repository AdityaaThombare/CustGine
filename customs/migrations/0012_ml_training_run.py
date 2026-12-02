# Generated manually to match customs.models.MLTrainingRun cleanly.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("customs", "0011_row_level_security"),
    ]

    operations = [
        migrations.CreateModel(
            name="MLTrainingRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("trigger", models.CharField(choices=[("OUTCOME", "Workflow outcome"), ("INPUT", "Immediate input"), ("MANUAL", "Manual / API"), ("SCHEDULED", "Scheduled"), ("LIVE_TEST", "Live test only")], default="MANUAL", max_length=15)),
                ("models_trained", models.JSONField(default=list)),
                ("live_rows", models.PositiveIntegerField(default=0)),
                ("synthetic_rows", models.PositiveIntegerField(default=0)),
                ("champion_metrics", models.JSONField(blank=True, default=dict)),
                ("challenger_metrics", models.JSONField(blank=True, default=dict)),
                ("live_test_metrics", models.JSONField(blank=True, default=dict)),
                ("artifact_versions", models.JSONField(blank=True, default=dict)),
                ("promoted", models.BooleanField(default=False)),
                ("notes", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("triggered_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="ml_training_runs", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["-created_at", "-id"],
                "indexes": [models.Index(fields=["trigger", "created_at"], name="customs_mlt_trigger_c08a77_idx")],
            },
        ),
    ]
