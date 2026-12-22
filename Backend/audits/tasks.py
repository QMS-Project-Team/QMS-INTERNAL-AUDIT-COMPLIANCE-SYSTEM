
import logging
import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from celery import shared_task
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db.models import F, Q
from django.utils import timezone
from django.conf import settings
from .models import (
    AnnualAuditPlan,
    Audit,
    Notification,
    Project,
    AuditorAssignment,
    AuditReminderLog,
    AuditSchedule
)
from projects.models import ProjectMember

logger = logging.getLogger(__name__)
@shared_task
def test_celery_task():
    return "Celery is working with the QMS project!"

@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=10,
)
def send_annual_audit_plan_notification(self, plan_id):
   

    try:
        plan = AnnualAuditPlan.objects.get(id=plan_id)
        User = get_user_model()

        directors = User.objects.filter(role="DIRECTOR")

        subject = f"Annual Audit Plan - {plan.audit_year}"

        message = (
            f"Dear Director,\n\n"
            f"QMS has created or updated the annual audit plan "
            f"for {plan.audit_year}.\n\n"
            f"Cycle 1: {plan.cycle_1_start} to {plan.cycle_1_end}\n"
            f"Cycle 2: {plan.cycle_2_start} to {plan.cycle_2_end}\n\n"
            f"Please create or confirm the projects required "
            f"for these audit cycles.\n\n"
            f"Regards,\nQMS System"
        )
        for director in directors:
            # Create/update the in-app notification.
            Notification.objects.update_or_create(
                recipient=director,
                notification_type=(
                    Notification.NotificationType.ANNUAL_AUDIT_PLAN
                ),
                title=subject,
                message=message,
                is_read=False,
            )
            
            # Send an email if the Director has an email address.
            if director.email:
                send_mail(
                    subject=subject,
                    message=message,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[director.email],
                    using="default",
                    fail_silently=False,
                )

        return f"Notifications processed for audit plan {plan_id}."

    except Exception as exc:
        raise self.retry(exc=exc)


@shared_task(bind=True, max_retries=3, default_retry_delay=10)
def send_project_created_notification(self, project_id):
    try:
        project = Project.objects.select_related(
            "department", "project_owner"
        ).get(id=project_id)

        User = get_user_model()

        # Notify all QMS users
        qms_users = User.objects.filter(role=User.Role.QMS)

        subject = f"New Project Created: {project.project_code}"

        message = (
            "Dear QMS Team,\n\n"
            "A new project has been created in the QMS system.\n\n"
            f"Project Code: {project.project_code}\n"
            f"Project Name: {project.name}\n"
            f"Department: {project.department.name}\n"
            f"Project Owner: {project.project_owner.username}\n"
            f"Status: {project.get_status_display()}\n\n"
            "Please review the project and proceed with the "
            "applicable audit planning activities.\n\n"
            "Regards,\nQMS System"
        )

        for user in qms_users:
            # Create the in-app notification without duplicating it
            Notification.objects.get_or_create(
                recipient=user,
                notification_type=Notification.NotificationType.PROJECT,
                title=subject,
                defaults={
                    "message": message,
                    "is_read": False,
                },
            )

            # Send the email if the QMS user has an email address
            if user.email:
                send_mail(
                    subject=subject,
                    message=message,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    using="default",
                    fail_silently=False,
                )

        return f"Project notification processed for project {project_id}."

    except Exception as exc:
        raise self.retry(exc=exc)


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=10,
)
def send_auditor_assignment_notification(self, assignment_id):
    try:
        assignment = AuditorAssignment.objects.select_related(
            "audit",
            "audit__project",
            "audit__framework",
            "auditor",
        ).get(id=assignment_id)

        audit = assignment.audit
        auditor = assignment.auditor

        subject = f"Auditor Assignment - {audit.audit_code}"

        message = (
            f"Dear {auditor.username},\n\n"
            "You have been assigned as an internal auditor.\n\n"
            f"Audit Code: {audit.audit_code}\n"
            f"Project: {audit.project.name}\n"
            f"Framework: {audit.framework.name}\n"
            f"Assignment Type: "
            f"{assignment.get_assignment_type_display()}\n"
            f"Planned Start Date: {audit.planned_start_date}\n"
            f"Planned End Date: {audit.planned_end_date}\n\n"
            "Please log in to the QMS system and complete your "
            "auditor orientation before starting the audit.\n\n"
            "Regards,\nQMS System"
        )

        # Create one in-app notification for this assignment.
        notification, created = Notification.objects.get_or_create(
            recipient=auditor,
            notification_type=(
                Notification.NotificationType.AUDIT_ASSIGNMENT
            ),
            title=subject,
            defaults={
                "message": message,
                "is_read": False,
            },
        )

        # Send email only if a notification already existed
        # or was just created. See the retry note below.
        if auditor.email:
            send_mail(
                subject=subject,
                message=message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[auditor.email],
                using="default",
                fail_silently=False,
            )

        return (
            f"Auditor assignment notification processed "
            f"for assignment {assignment_id}."
        )

    except AuditorAssignment.DoesNotExist:
        # The assignment may have been removed before execution.
        return f"Assignment {assignment_id} not found."

    except Exception as exc:
        raise self.retry(exc=exc)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def send_scheduled_audit_reminders(self):
    try:
        reminder_timezone = ZoneInfo(settings.TIME_ZONE)
        today = timezone.localdate(timezone=reminder_timezone)
        _recover_incomplete_audit_reminders()

        for reminder_days in settings.AUDIT_REMINDER_DAYS:
            target_date = today + timedelta(days=reminder_days)
            day_start = datetime.combine(
                target_date,
                time.min,
                tzinfo=reminder_timezone,
            )
            next_day_start = day_start + timedelta(days=1)
            schedules = AuditSchedule.objects.filter(
                scheduled_start__gte=day_start,
                scheduled_start__lt=next_day_start,
                status__in=[
                    AuditSchedule.Status.SCHEDULED,
                    AuditSchedule.Status.CONFIRMED,
                ],
                audit__status=Audit.Status.ASSIGNED,
            ).select_related(
                "audit",
                "audit__project",
                "audit__framework",
            )
            for schedule in schedules:
                audit = schedule.audit
                for recipient, recipient_role in (
                    _audit_reminder_recipient_roles(audit).values()
                ):
                    _deliver_audit_reminder(
                        schedule=schedule,
                        recipient=recipient,
                        recipient_role=recipient_role,
                        reminder_days=reminder_days,
                    )

        return "Scheduled audit reminders processed successfully."

    except Exception as exc:
        logger.exception("Scheduled audit reminder delivery failed.")
        raise self.retry(exc=exc)


def _audit_reminder_recipient_roles(audit):
    recipient_roles = {}
    assignments = AuditorAssignment.objects.filter(
        audit=audit
    ).select_related("auditor")
    for assignment in assignments:
        recipient_roles[assignment.auditor_id] = (
            assignment.auditor,
            assignment.get_assignment_type_display(),
        )

    team_members = ProjectMember.objects.filter(
        project=audit.project
    ).select_related("employee")
    for membership in team_members:
        if membership.employee_id in recipient_roles:
            user, role = recipient_roles[membership.employee_id]
            recipient_roles[membership.employee_id] = (
                user,
                f"{role} and audited project team member",
            )
        else:
            recipient_roles[membership.employee_id] = (
                membership.employee,
                "audited project team member",
            )
    return recipient_roles


def _recover_incomplete_audit_reminders():
    now = timezone.now()
    stale_before = now - timedelta(
        seconds=settings.AUDIT_REMINDER_STALE_CLAIM_SECONDS
    )
    eligible_schedule = Q(
        audit__status=Audit.Status.ASSIGNED,
        audit__schedule__status__in=[
            AuditSchedule.Status.SCHEDULED,
            AuditSchedule.Status.CONFIRMED,
        ],
        audit__schedule__scheduled_start__gt=now,
        schedule_revision=F("audit__schedule__schedule_revision"),
    )
    incomplete_stale_claims = (
        Q(status=AuditReminderLog.Status.PENDING)
        | Q(
            status=AuditReminderLog.Status.SENDING,
            claimed_at__lt=stale_before,
        )
    )
    AuditReminderLog.objects.filter(
        incomplete_stale_claims
    ).exclude(eligible_schedule).update(
        status=AuditReminderLog.Status.FAILED,
        claimed_at=None,
        claim_token=None,
        last_error="Reminder was not delivered because its audit is no longer eligible.",
    )

    claimable_states = (
        Q(status__in=[
            AuditReminderLog.Status.PENDING,
            AuditReminderLog.Status.FAILED,
        ])
        | Q(
            status=AuditReminderLog.Status.SENDING,
            claimed_at__isnull=True,
        )
        | Q(
            status=AuditReminderLog.Status.SENDING,
            claimed_at__lt=stale_before,
        )
    )
    logs = AuditReminderLog.objects.filter(
        claimable_states,
        eligible_schedule,
    ).select_related(
        "audit",
        "audit__project",
        "audit__framework",
        "audit__schedule",
        "recipient",
    )

    for log in logs:
        recipient_role = _audit_reminder_recipient_roles(log.audit).get(
            log.recipient_id
        )
        if recipient_role is None:
            AuditReminderLog.objects.filter(
                pk=log.pk,
                status=log.status,
            ).update(
                status=AuditReminderLog.Status.FAILED,
                claimed_at=None,
                claim_token=None,
                last_error="Reminder recipient is no longer assigned.",
            )
            continue
        _, role = recipient_role
        _deliver_audit_reminder(
            schedule=log.audit.schedule,
            recipient=log.recipient,
            recipient_role=role,
            reminder_days=log.reminder_days,
        )


def _claim_audit_reminder(log_id):
    now = timezone.now()
    stale_before = now - timedelta(
        seconds=settings.AUDIT_REMINDER_STALE_CLAIM_SECONDS
    )
    claimable_states = (
        Q(status__in=[
            AuditReminderLog.Status.PENDING,
            AuditReminderLog.Status.FAILED,
        ])
        | Q(
            status=AuditReminderLog.Status.SENDING,
            claimed_at__isnull=True,
        )
        | Q(
            status=AuditReminderLog.Status.SENDING,
            claimed_at__lt=stale_before,
        )
    )
    claim_token = uuid.uuid4()
    claimed = AuditReminderLog.objects.filter(
        pk=log_id
    ).filter(claimable_states).update(
        status=AuditReminderLog.Status.SENDING,
        claimed_at=now,
        claim_token=claim_token,
        attempts=F("attempts") + 1,
        last_error="",
    )
    return claim_token if claimed == 1 else None


def _deliver_audit_reminder(
    *,
    schedule,
    recipient,
    recipient_role,
    reminder_days,
):
    audit = schedule.audit
    subject = (
        f"Audit Reminder - {audit.audit_code} - "
        f"{reminder_days} Days Remaining"
    )
    message = (
        f"Dear {recipient.username},\n\n"
        f"This is a reminder that the internal audit is scheduled in "
        f"{reminder_days} days.\n\n"
        f"Audit Code: {audit.audit_code}\n"
        f"Project: {audit.project.name}\n"
        f"Framework: {audit.framework.name}\n"
        f"Recipient Role: {recipient_role}\n"
        f"Scheduled Start: {schedule.scheduled_start}\n"
        f"Scheduled End: {schedule.scheduled_end}\n\n"
        "Please prepare for the upcoming audit.\n\n"
        "Regards,\nQMS System"
    )

    log, _ = AuditReminderLog.objects.get_or_create(
        audit=audit,
        recipient=recipient,
        reminder_days=reminder_days,
        schedule_revision=schedule.schedule_revision,
        defaults={"status": AuditReminderLog.Status.PENDING},
    )
    claim_token = _claim_audit_reminder(log.pk)
    if claim_token is None:
        return False

    try:
        Notification.objects.get_or_create(
            reminder_log=log,
            defaults={
                "recipient": recipient,
                "notification_type": (
                    Notification.NotificationType.AUDIT_REMINDER
                ),
                "title": subject,
                "message": message,
                "is_read": False,
            },
        )

        if recipient.email:
            sent_count = send_mail(
                subject=subject,
                message=message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[recipient.email],
                using="default",
                fail_silently=False,
            )
            if sent_count != 1:
                raise RuntimeError(
                    f"Email backend reported {sent_count} messages sent."
                )
    except Exception as exc:
        AuditReminderLog.objects.filter(
            pk=log.pk,
            status=AuditReminderLog.Status.SENDING,
            claim_token=claim_token,
        ).update(
            status=AuditReminderLog.Status.FAILED,
            claimed_at=None,
            claim_token=None,
            last_error=str(exc)[:4000],
        )
        raise

    completed = AuditReminderLog.objects.filter(
        pk=log.pk,
        status=AuditReminderLog.Status.SENDING,
        claim_token=claim_token,
    ).update(
        status=AuditReminderLog.Status.SENT,
        sent_at=timezone.now(),
        claimed_at=None,
        claim_token=None,
        last_error="",
    )
    if completed != 1:
        logger.warning(
            "Reminder delivery claim expired before completion: log=%s",
            log.pk,
        )
        return False
    return True
