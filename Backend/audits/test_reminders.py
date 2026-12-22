from datetime import date, datetime, time, timedelta
import uuid
from zoneinfo import ZoneInfo
from unittest.mock import patch

from celery.exceptions import Retry
from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Department, User
from config.celery import app as celery_app
from frameworks.models import Framework
from projects.models import Project, ProjectMember

from .models import (
    Audit,
    AuditReminderLog,
    AuditSchedule,
    AuditorAssignment,
    Notification,
)
from .tasks import _claim_audit_reminder, send_scheduled_audit_reminders


class AuditReminderTaskTests(TestCase):
    reminder_timezone = ZoneInfo("Asia/Kolkata")

    def setUp(self):
        self.today = date(2026, 6, 1)
        self.department = Department.objects.create(name="QA")
        self.owner = self.make_user("owner", User.Role.DIRECTOR)
        self.auditor_primary = self.make_user("auditor1", User.Role.EMPLOYEE)
        self.auditor_secondary = self.make_user("auditor2", User.Role.EMPLOYEE)
        self.team_primary = self.make_user("team1", User.Role.EMPLOYEE)
        self.team_secondary = self.make_user("team2", User.Role.EMPLOYEE)

        self.project = Project.objects.create(
            project_code="REM-P1",
            name="Reminder Project",
            department=self.department,
            project_owner=self.owner,
        )
        ProjectMember.objects.create(
            project=self.project,
            employee=self.team_primary,
            poc_type=ProjectMember.POCType.PRIMARY,
        )
        ProjectMember.objects.create(
            project=self.project,
            employee=self.team_secondary,
            poc_type=ProjectMember.POCType.SECONDARY,
        )

        self.framework = Framework.objects.create(
            name="ISO 9001",
            code="ISO9001",
        )
        self.audit = Audit.objects.create(
            audit_code="REM-A1",
            project=self.project,
            department=self.department,
            framework=self.framework,
            created_by=self.owner,
            planned_start_date=self.today,
            planned_end_date=self.today + timedelta(days=5),
            status=Audit.Status.ASSIGNED,
        )
        self.schedule = AuditSchedule.objects.create(
            audit=self.audit,
            scheduled_start=self.start_in_days(2),
            scheduled_end=self.start_in_days(2) + timedelta(hours=4),
            status=AuditSchedule.Status.SCHEDULED,
            scheduled_by=self.owner,
        )
        AuditorAssignment.objects.create(
            audit=self.audit,
            auditor=self.auditor_primary,
            assignment_type=AuditorAssignment.AssignmentType.PRIMARY,
            assigned_by=self.owner,
        )
        AuditorAssignment.objects.create(
            audit=self.audit,
            auditor=self.auditor_secondary,
            assignment_type=AuditorAssignment.AssignmentType.SECONDARY,
            assigned_by=self.owner,
        )

    def make_user(self, username, role):
        return User.objects.create_user(
            username=username,
            password="pw",
            employee_id=username.upper(),
            email=f"{username}@example.test",
            role=role,
            department=self.department,
        )

    def start_in_days(self, days, start_time=time(9, 0)):
        return datetime.combine(
            self.today + timedelta(days=days),
            start_time,
            tzinfo=self.reminder_timezone,
        )

    def run_task(self, reminder_days):
        mail_settings = {
            "default": {
                "BACKEND": "django.core.mail.backends.locmem.EmailBackend",
                "OPTIONS": {},
            }
        }
        with override_settings(
            AUDIT_REMINDER_DAYS=tuple(reminder_days),
            TIME_ZONE="Asia/Kolkata",
            MAILERS=mail_settings,
        ):
            with patch(
                "audits.tasks.timezone.localdate",
                return_value=self.today,
            ):
                return send_scheduled_audit_reminders.apply(
                    throw=True
                ).result

    def assert_delivered_to_all_recipients(self, reminder_days):
        logs = AuditReminderLog.objects.filter(reminder_days=reminder_days)
        notifications = Notification.objects.filter(
            notification_type=Notification.NotificationType.AUDIT_REMINDER
        )
        self.assertEqual(logs.count(), 4)
        self.assertEqual(notifications.count(), 4)
        self.assertSetEqual(
            set(logs.values_list("recipient_id", flat=True)),
            {
                self.auditor_primary.id,
                self.auditor_secondary.id,
                self.team_primary.id,
                self.team_secondary.id,
            },
        )
        self.assertTrue(
            logs.filter(status=AuditReminderLog.Status.SENT).count() == 4
        )

    def test_two_day_reminder_reaches_auditors_and_audited_team(self):
        self.schedule.scheduled_start = self.start_in_days(2)
        self.schedule.scheduled_end = self.start_in_days(2) + timedelta(hours=4)
        self.schedule.save(update_fields=["scheduled_start", "scheduled_end"])

        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            self.run_task((2,))

        self.assertEqual(send_mail.call_count, 4)
        self.assert_delivered_to_all_recipients(2)

    def test_one_day_reminder_is_sent(self):
        self.schedule.scheduled_start = self.start_in_days(1)
        self.schedule.scheduled_end = self.start_in_days(1) + timedelta(hours=4)
        self.schedule.save(update_fields=["scheduled_start", "scheduled_end"])

        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            self.run_task((1,))

        self.assertEqual(send_mail.call_count, 4)
        self.assert_delivered_to_all_recipients(1)

    def test_configured_offsets_are_used(self):
        self.schedule.scheduled_start = self.start_in_days(3)
        self.schedule.scheduled_end = self.start_in_days(3) + timedelta(hours=4)
        self.schedule.save(update_fields=["scheduled_start", "scheduled_end"])

        with patch("audits.tasks.send_mail", return_value=1):
            self.run_task((3,))

        self.assertEqual(
            set(AuditReminderLog.objects.values_list("reminder_days", flat=True)),
            {3},
        )
        self.assertEqual(AuditReminderLog.objects.count(), 4)

    def test_repeated_task_run_does_not_duplicate_delivery(self):
        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            self.run_task((2,))
            self.run_task((2,))

        self.assertEqual(send_mail.call_count, 4)
        self.assertEqual(AuditReminderLog.objects.count(), 4)
        self.assertEqual(
            Notification.objects.filter(
                notification_type=Notification.NotificationType.AUDIT_REMINDER
            ).count(),
            4,
        )

    def test_only_one_worker_can_claim_a_pending_reminder(self):
        log = AuditReminderLog.objects.create(
            audit=self.audit,
            recipient=self.auditor_primary,
            reminder_days=2,
            schedule_revision=self.schedule.schedule_revision,
        )

        first_claim = _claim_audit_reminder(log.pk)
        second_claim = _claim_audit_reminder(log.pk)

        self.assertIsNotNone(first_claim)
        self.assertIsNone(second_claim)
        log.refresh_from_db()
        self.assertEqual(log.status, AuditReminderLog.Status.SENDING)
        self.assertEqual(log.claim_token, first_claim)
        self.assertEqual(log.attempts, 1)

    def test_stale_sending_reminder_is_recovered(self):
        stale_time = timezone.now() - timedelta(
            seconds=settings.AUDIT_REMINDER_STALE_CLAIM_SECONDS + 1
        )
        log = AuditReminderLog.objects.create(
            audit=self.audit,
            recipient=self.auditor_primary,
            reminder_days=2,
            schedule_revision=self.schedule.schedule_revision,
            status=AuditReminderLog.Status.SENDING,
            attempts=1,
            claimed_at=stale_time,
            claim_token=uuid.uuid4(),
        )

        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            self.run_task((2,))

        log.refresh_from_db()
        self.assertEqual(log.status, AuditReminderLog.Status.SENT)
        self.assertEqual(log.attempts, 2)
        self.assertIsNone(log.claimed_at)
        self.assertIsNone(log.claim_token)
        self.assertEqual(send_mail.call_count, 4)

    def test_fresh_sending_reminder_is_not_claimed_again(self):
        log = AuditReminderLog.objects.create(
            audit=self.audit,
            recipient=self.auditor_primary,
            reminder_days=2,
            schedule_revision=self.schedule.schedule_revision,
            status=AuditReminderLog.Status.SENDING,
            attempts=1,
            claimed_at=timezone.now(),
            claim_token=uuid.uuid4(),
        )

        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            self.run_task((2,))

        log.refresh_from_db()
        self.assertEqual(log.status, AuditReminderLog.Status.SENDING)
        self.assertEqual(log.attempts, 1)
        self.assertEqual(send_mail.call_count, 3)

    def test_stale_sending_reminder_for_ineligible_audit_is_failed(self):
        stale_time = timezone.now() - timedelta(
            seconds=settings.AUDIT_REMINDER_STALE_CLAIM_SECONDS + 1
        )
        log = AuditReminderLog.objects.create(
            audit=self.audit,
            recipient=self.auditor_primary,
            reminder_days=2,
            schedule_revision=self.schedule.schedule_revision,
            status=AuditReminderLog.Status.SENDING,
            attempts=1,
            claimed_at=stale_time,
            claim_token=uuid.uuid4(),
        )
        self.audit.status = Audit.Status.IN_PROGRESS
        self.audit.save(update_fields=["status"])

        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            self.run_task((2,))

        log.refresh_from_db()
        self.assertEqual(log.status, AuditReminderLog.Status.FAILED)
        self.assertIsNone(log.claimed_at)
        self.assertIsNone(log.claim_token)
        self.assertIn("no longer eligible", log.last_error)
        self.assertEqual(send_mail.call_count, 0)

    def test_pending_reminder_for_ineligible_audit_is_failed(self):
        log = AuditReminderLog.objects.create(
            audit=self.audit,
            recipient=self.auditor_primary,
            reminder_days=2,
            schedule_revision=self.schedule.schedule_revision,
            status=AuditReminderLog.Status.PENDING,
        )
        self.audit.status = Audit.Status.IN_PROGRESS
        self.audit.save(update_fields=["status"])

        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            self.run_task((2,))

        log.refresh_from_db()
        self.assertEqual(log.status, AuditReminderLog.Status.FAILED)
        self.assertIsNone(log.claimed_at)
        self.assertIsNone(log.claim_token)
        self.assertIn("no longer eligible", log.last_error)
        self.assertEqual(send_mail.call_count, 0)

    def test_rescheduled_audit_uses_new_revision_and_retains_history(self):
        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            self.run_task((2,))
            self.schedule.scheduled_start = self.start_in_days(3)
            self.schedule.scheduled_end = self.start_in_days(3) + timedelta(hours=4)
            self.schedule.save(update_fields=["scheduled_start", "scheduled_end"])
            self.assertEqual(self.schedule.schedule_revision, 2)
            self.run_task((3,))

        self.assertEqual(send_mail.call_count, 8)
        self.assertEqual(AuditReminderLog.objects.count(), 8)
        self.assertSetEqual(
            set(AuditReminderLog.objects.values_list("schedule_revision", flat=True)),
            {1, 2},
        )
        self.assertEqual(
            Notification.objects.filter(
                notification_type=Notification.NotificationType.AUDIT_REMINDER
            ).count(),
            8,
        )

    def test_in_progress_and_unscheduled_audits_are_excluded(self):
        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            for status in (Audit.Status.IN_PROGRESS, Audit.Status.CLOSED):
                self.audit.status = status
                self.audit.save(update_fields=["status"])
                self.run_task((2,))

            self.audit.status = Audit.Status.ASSIGNED
            self.audit.save(update_fields=["status"])
            self.schedule.status = AuditSchedule.Status.PENDING
            self.schedule.save(update_fields=["status"])
            self.run_task((2,))

        self.assertEqual(send_mail.call_count, 0)
        self.assertEqual(AuditReminderLog.objects.count(), 0)
        self.assertEqual(Notification.objects.count(), 0)

    def test_timezone_boundary_uses_asia_kolkata_calendar_date(self):
        self.schedule.scheduled_start = self.start_in_days(2, time(0, 30))
        self.schedule.scheduled_end = self.start_in_days(2, time(0, 30)) + timedelta(hours=4)
        self.schedule.save(update_fields=["scheduled_start", "scheduled_end"])
        self.assertEqual(
            self.schedule.scheduled_start.astimezone(ZoneInfo("UTC")).date(),
            self.today + timedelta(days=1),
        )

        with patch("audits.tasks.send_mail", return_value=1):
            self.run_task((2,))

        self.assert_delivered_to_all_recipients(2)

    def test_email_failure_is_logged_and_celery_retry_can_complete_delivery(self):
        mail_settings = {
            "default": {
                "BACKEND": "django.core.mail.backends.locmem.EmailBackend",
                "OPTIONS": {},
            }
        }
        with override_settings(
            AUDIT_REMINDER_DAYS=(2,),
            TIME_ZONE="Asia/Kolkata",
            MAILERS=mail_settings,
        ):
            with patch(
                "audits.tasks.timezone.localdate",
                return_value=self.today,
            ):
                with patch(
                    "audits.tasks.send_mail",
                    side_effect=OSError("SMTP unavailable"),
                ):
                    with patch.object(
                        send_scheduled_audit_reminders,
                        "retry",
                        side_effect=Retry("retrying reminder"),
                    ):
                        with self.assertRaises(Retry):
                            send_scheduled_audit_reminders.apply(throw=True)

        failed_log = AuditReminderLog.objects.get()
        self.assertEqual(failed_log.status, AuditReminderLog.Status.FAILED)
        self.assertEqual(failed_log.attempts, 1)
        self.assertIn("SMTP unavailable", failed_log.last_error)

        with patch("audits.tasks.send_mail", return_value=1) as send_mail:
            self.run_task((2,))

        failed_log.refresh_from_db()
        self.assertEqual(failed_log.status, AuditReminderLog.Status.SENT)
        self.assertEqual(failed_log.attempts, 2)
        self.assertEqual(send_mail.call_count, 4)
        self.assertEqual(AuditReminderLog.objects.count(), 4)

    def test_beat_registers_reminder_task_once_daily(self):
        entry = settings.CELERY_BEAT_SCHEDULE[
            "send-scheduled-audit-reminders-daily"
        ]
        celery_app.loader.import_default_modules()
        self.assertEqual(
            entry["task"],
            "audits.tasks.send_scheduled_audit_reminders",
        )
        self.assertIn(entry["task"], celery_app.tasks)
        self.assertEqual(entry["schedule"]._orig_hour, 8)
        self.assertEqual(entry["schedule"]._orig_minute, 0)
        self.assertEqual(settings.TIME_ZONE, "Asia/Kolkata")
        self.assertEqual(settings.CELERY_TIMEZONE, settings.TIME_ZONE)
