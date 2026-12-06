from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import Department, User

from .models import Project, ProjectMember


def make_user(username, role, department):
    return User.objects.create_user(
        username=username,
        password="pw",
        employee_id=username.upper(),
        role=role,
        department=department,
    )


class CompetitorProjectTests(TestCase):
    def setUp(self):
        self.qa = Department.objects.create(name="QA")
        self.dev = Department.objects.create(name="DEV")
        self.hr = Department.objects.create(name="HR")

        self.director1 = make_user("dir1", User.Role.DIRECTOR, self.qa)
        self.director2 = make_user("dir2", User.Role.DIRECTOR, self.dev)
        self.qms = make_user("qms", User.Role.QMS, self.qa)

        self.emp_a = make_user("empa", User.Role.EMPLOYEE, self.qa)
        self.emp_b = make_user("empb", User.Role.EMPLOYEE, self.dev)
        self.emp_c = make_user("empc", User.Role.EMPLOYEE, self.hr)

        self.project_a = Project.objects.create(
            project_code="PRJ-A",
            name="Project A",
            department=self.qa,
            project_owner=self.director1,
        )
        self.project_b = Project.objects.create(
            project_code="PRJ-B",
            name="Project B",
            department=self.dev,
            project_owner=self.director2,
        )
        self.project_c = Project.objects.create(
            project_code="PRJ-C",
            name="Project C",
            department=self.hr,
            project_owner=self.director2,
        )

        ProjectMember.objects.create(
            project=self.project_a,
            employee=self.emp_a,
            poc_type=ProjectMember.POCType.PRIMARY,
        )
        ProjectMember.objects.create(
            project=self.project_b,
            employee=self.emp_b,
            poc_type=ProjectMember.POCType.PRIMARY,
        )
        ProjectMember.objects.create(
            project=self.project_c,
            employee=self.emp_c,
            poc_type=ProjectMember.POCType.PRIMARY,
        )

        self.client = APIClient()

    def test_director_can_mark_cross_owner_competitors_symmetrically(self):
        self.client.force_authenticate(self.director1)
        response = self.client.patch(
            f"/api/projects/{self.project_a.id}/",
            {"competitor_projects": [self.project_b.id]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["competitor_projects"], [self.project_b.id])
        self.assertEqual(
            [c["project_code"] for c in response.data["competitor_project_details"]],
            ["PRJ-B"],
        )

        self.project_b.refresh_from_db()
        self.assertTrue(
            self.project_b.competitor_projects.filter(id=self.project_a.id).exists()
        )

    def test_project_cannot_mark_itself_as_competitor(self):
        self.client.force_authenticate(self.director1)
        response = self.client.patch(
            f"/api/projects/{self.project_a.id}/",
            {"competitor_projects": [self.project_a.id]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_competitor_candidates_permissions(self):
        self.client.force_authenticate(self.director1)
        dir_resp = self.client.get("/api/projects/competitor-candidates/")
        self.assertEqual(dir_resp.status_code, 200)
        self.assertEqual(
            [p["project_code"] for p in dir_resp.data],
            ["PRJ-A", "PRJ-B", "PRJ-C"],
        )

        self.client.force_authenticate(self.emp_a)
        emp_resp = self.client.get("/api/projects/competitor-candidates/")
        self.assertEqual(emp_resp.status_code, 403)

    def test_eligible_auditors_excludes_competitor_project_members(self):
        self.project_a.competitor_projects.add(self.project_b)

        self.client.force_authenticate(self.qms)
        resp_a = self.client.get(f"/api/projects/{self.project_a.id}/eligible-auditors/")
        self.assertEqual(resp_a.status_code, 200)
        self.assertEqual([item["employee"] for item in resp_a.data], [self.emp_c.id])

        # Symmetric: Project B also excludes Project A's members
        resp_b = self.client.get(f"/api/projects/{self.project_b.id}/eligible-auditors/")
        self.assertEqual(resp_b.status_code, 200)
        self.assertEqual([item["employee"] for item in resp_b.data], [self.emp_c.id])
