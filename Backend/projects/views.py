from django.db import transaction
from django.shortcuts import get_object_or_404

from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import PermissionDenied

from accounts.permissions import IsDirector, IsQMS, IsDirectorOrQMS
from accounts.models import User
from audits.models import Audit,AuditorAssignment
from .models import Project,ProjectMember
from .serializers import ProjectSerializer,ProjectMemberSerializer
from audits.tasks import send_project_created_notification

class ProjectViewSet(ModelViewSet):
    serializer_class = ProjectSerializer
    def get_permissions(self):

        if self.action in ["list", "retrieve"]:
            permission_classes = [
                IsAuthenticated,
            ]

        elif self.action == "create":
            permission_classes = [
                IsDirector,
            ]

        elif self.action in ["update", "partial_update", "destroy"]:
            permission_classes = [
                IsDirector,
            ]

        elif self.action == "competitor_candidates":
            permission_classes = [
                IsDirectorOrQMS,
            ]

        else:
            permission_classes = [
                IsAuthenticated,
            ]

        return [
            permission()
            for permission in permission_classes
        ]

    def get_queryset(self):
        user = self.request.user

        queryset = Project.objects.select_related(
            "department",
            "project_owner"
        ).prefetch_related(
            "competitor_projects",
            "competitor_projects__department",
        )

        if user.role == User.Role.DIRECTOR:
            return queryset.filter(project_owner=user)

        if user.role == User.Role.QMS:
            return queryset

        return queryset.none()

    def perform_create(self, serializer):
        project = serializer.save(project_owner=self.request.user)

        transaction.on_commit(
            lambda: send_project_created_notification.delay(project.id)
        )

    @action(detail=False, methods=["get"], url_path="competitor-candidates")
    def competitor_candidates(self, request):
        """All projects across owners so Directors can mark cross-team competitors."""
        projects = Project.objects.select_related("department").order_by("project_code")
        data = [
            {
                "id": p.id,
                "project_code": p.project_code,
                "name": p.name,
                "department": p.department_id,
                "department_name": p.department.name,
                "status": p.status,
            }
            for p in projects
        ]
        return Response(data)


class ProjectMemberViewSet(ModelViewSet):

    serializer_class = ProjectMemberSerializer
    permission_classes = [IsDirector]

    def get_queryset(self):

        project_id = self.kwargs["project_id"]

        return ProjectMember.objects.filter(
            project_id=project_id,
            project__project_owner=self.request.user
        ).select_related(
            "employee",
            "project",
            "project__department"
        )

    def perform_create(self, serializer):

        project_id = self.kwargs["project_id"]

        try:
            project = Project.objects.get(
                id=project_id
            )
        except Project.DoesNotExist:
            from rest_framework.exceptions import NotFound
            raise NotFound("Project not found.")

        if project.project_owner != self.request.user:
            raise PermissionDenied(
                "You can only manage members of your own projects."
            )

        serializer.save(
            project=project,
            poc_type=ProjectMember.POCType.NONE
        )



class POCListView(APIView):

    permission_classes = [IsQMS]

    def get(self, request):

        pocs = ProjectMember.objects.filter(
            poc_type__in=[
                ProjectMember.POCType.PRIMARY,
                ProjectMember.POCType.SECONDARY,
                ProjectMember.POCType.ADDITIONAL,
            ]
        ).select_related(
            "employee",
            "project",
            "project__department"
        )

        data = [
            {
                "id": poc.id,
                "employee": poc.employee.id,
                "employee_name": poc.employee.username,
                "project": poc.project.id,
                "project_name": poc.project.name,
                "project_code": poc.project.project_code,
                "department": poc.project.department.name,
                "poc_type": poc.poc_type,
            }
            for poc in pocs
        ]

        return Response(data)


class EligibleAuditorListView(APIView):

    permission_classes = [IsQMS]

    def get(self, request, project_id):
        project = get_object_or_404(Project, id=project_id)

        competitor_ids = project.competitor_projects.values_list("id", flat=True)
        competitor_member_ids = ProjectMember.objects.filter(
            project_id__in=competitor_ids
        ).values_list("employee_id", flat=True)

        active_auditor_ids = AuditorAssignment.objects.filter(
            audit__status__in=[
                Audit.Status.PENDING_ASSIGNMENT,
                Audit.Status.ASSIGNED,
                Audit.Status.IN_PROGRESS,
                Audit.Status.PENDING_CLOSURE,
            ]
        ).values_list("auditor_id", flat=True)


        eligible_pocs = ProjectMember.objects.filter(
            employee__role=User.Role.EMPLOYEE,
            poc_type__in=[
                ProjectMember.POCType.PRIMARY,
                ProjectMember.POCType.SECONDARY,
                ProjectMember.POCType.ADDITIONAL,
            ]
        ).exclude(
            project_id=project_id
        ).exclude(
            project_id__in=competitor_ids
        ).exclude(
            employee_id__in=competitor_member_ids
        ).exclude(
            employee_id__in=active_auditor_ids
        ).select_related(
            "employee",
            "project",
            "project__department"
        )

        data = [
            {
                "id": poc.id,
                "employee": poc.employee.id,
                "employee_name": poc.employee.username,
                "project": poc.project.id,
                "project_name": poc.project.name,
                "project_code": poc.project.project_code,
                "department": poc.project.department.name,
                "poc_type": poc.poc_type,
            }
            for poc in eligible_pocs
        ]

        return Response(data)