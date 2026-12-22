# Generated for QMS-37. Existing reminder rows were created only after
# successful delivery, so they are preserved as SENT at revision 1.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("audits", "0018_alter_annualauditplan_audit_year_auditreminderlog"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="auditreminderlog",
            name="unique_audit_auditor_reminder",
        ),
        migrations.RenameField(
            model_name="auditreminderlog",
            old_name="auditor",
            new_name="recipient",
        ),
        migrations.AlterField(
            model_name="auditreminderlog",
            name="recipient",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="audit_reminder_logs",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="auditschedule",
            name="schedule_revision",
            field=models.PositiveIntegerField(default=1, editable=False),
        ),
        migrations.AddField(
            model_name="auditreminderlog",
            name="schedule_revision",
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddField(
            model_name="auditreminderlog",
            name="status",
            field=models.CharField(
                choices=[
                    ("PENDING", "Pending"),
                    ("SENDING", "Sending"),
                    ("FAILED", "Failed"),
                    ("SENT", "Sent"),
                ],
                default="SENT",
                max_length=10,
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="auditreminderlog",
            name="attempts",
            field=models.PositiveSmallIntegerField(default=1),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="auditreminderlog",
            name="attempts",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="auditreminderlog",
            name="claimed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="auditreminderlog",
            name="claim_token",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="auditreminderlog",
            name="last_error",
            field=models.TextField(blank=True),
        ),
        migrations.AlterField(
            model_name="auditreminderlog",
            name="reminder_days",
            field=models.PositiveSmallIntegerField(),
        ),
        migrations.AlterField(
            model_name="auditreminderlog",
            name="sent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="auditreminderlog",
            name="status",
            field=models.CharField(
                choices=[
                    ("PENDING", "Pending"),
                    ("SENDING", "Sending"),
                    ("FAILED", "Failed"),
                    ("SENT", "Sent"),
                ],
                default="PENDING",
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="notification",
            name="reminder_log",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="notification",
                to="audits.auditreminderlog",
            ),
        ),
        migrations.AddConstraint(
            model_name="auditreminderlog",
            constraint=models.UniqueConstraint(
                fields=(
                    "audit",
                    "recipient",
                    "reminder_days",
                    "schedule_revision",
                ),
                name="unique_audit_reminder_delivery",
            ),
        ),
    ]
