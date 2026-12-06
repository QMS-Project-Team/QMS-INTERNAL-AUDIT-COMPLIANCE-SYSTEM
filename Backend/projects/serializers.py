from rest_framework import serializers
from accounts.models import User
from .models import Project,ProjectMember


class ProjectSerializer(serializers.ModelSerializer):

    project_owner_name = serializers.CharField(
        source="project_owner.username",
        read_only=True
    )

    competitor_projects = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Project.objects.all(),
        required=False,
    )

    competitor_project_details = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = [
            "id",
            "project_code",
            "name",
            "department",
            "project_owner",
            "project_owner_name",
            "description",
            "status",
            "competitor_projects",
            "competitor_project_details",
            "created_at",
            "updated_at",
        ]

        read_only_fields = [
            "id",
            "project_owner",
            "project_owner_name",
            "competitor_project_details",
            "created_at",
            "updated_at",
        ]

    def validate_competitor_projects(self, competitors):
        if self.instance and any(p.id == self.instance.id for p in competitors):
            raise serializers.ValidationError(
                "A project cannot be marked as its own competitor."
            )
        return competitors

    def get_competitor_project_details(self, obj):
        return [
            {
                "id": comp.id,
                "project_code": comp.project_code,
                "name": comp.name,
                "department": comp.department_id,
                "department_name": comp.department.name,
            }
            for comp in obj.competitor_projects.all().order_by("project_code")
        ]


class ProjectMemberSerializer(serializers.ModelSerializer):

    employee_name = serializers.CharField(
        source="employee.username",
        read_only=True
    )

    class Meta:
        model = ProjectMember
        fields = [
            "id",
            "project",
            "employee",
            "employee_name",
            "poc_type",
            "created_at",
            "updated_at",
        ]

        read_only_fields = [
            "id",
            "project",
            "employee_name",
            "created_at",
            "updated_at",
        ]

    def validate_employee(self, employee):

        if employee.role != User.Role.EMPLOYEE:
            raise serializers.ValidationError(
                "Only Employees can be added as project members."
            )

        return employee
    
    def validate_poc_type(self, poc_type):
        if not self.instance:
            return poc_type

        project = self.instance.project

        if poc_type == ProjectMember.POCType.PRIMARY:
            if ProjectMember.objects.filter(
                project=project,
                poc_type=ProjectMember.POCType.PRIMARY
            ).exclude(id=self.instance.id).exists():
                raise serializers.ValidationError(
                    "This project already has a Primary POC."
                )

        if poc_type == ProjectMember.POCType.SECONDARY:
            if ProjectMember.objects.filter(
                project=project,
                poc_type=ProjectMember.POCType.SECONDARY
            ).exclude(id=self.instance.id).exists():
                raise serializers.ValidationError(
                    "This project already has a Secondary POC."
                )

        return poc_type
        