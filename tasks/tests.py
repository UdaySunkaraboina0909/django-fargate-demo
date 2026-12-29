from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Task


class HealthCheckTests(TestCase):
    def test_ok_when_database_answers(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_ok_even_when_called_by_ip_address_like_the_load_balancer(self):
        response = self.client.get("/healthz", HTTP_HOST="10.0.3.17:8000")
        self.assertEqual(response.status_code, 200)

    def test_other_paths_still_reject_unknown_hosts(self):
        response = self.client.get("/api/tasks/", HTTP_HOST="10.0.3.17:8000")
        self.assertEqual(response.status_code, 400)

    def test_503_when_database_is_down(self):
        with mock.patch("config.health.connection.cursor", side_effect=Exception("down")):
            response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["database"], "unreachable")


class TaskApiTests(TestCase):
    def setUp(self):
        self.api = APIClient()

    def test_create_then_read(self):
        created = self.api.post("/api/tasks/", {"title": "  Ship the demo  "}, format="json")
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["title"], "Ship the demo")          # trimmed
        self.assertFalse(created.json()["done"])
        fetched = self.api.get(f"/api/tasks/{created.json()['id']}/")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["title"], "Ship the demo")

    def test_blank_title_is_rejected(self):
        response = self.api.post("/api/tasks/", {"title": "   "}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("title", response.json())
        self.assertEqual(Task.objects.count(), 0)

    def test_list_is_paginated_and_filters_by_done(self):
        Task.objects.create(title="open one")
        Task.objects.create(title="finished one", done=True)
        everything = self.api.get("/api/tasks/").json()
        self.assertEqual(everything["count"], 2)
        done = self.api.get("/api/tasks/?done=true").json()
        self.assertEqual([t["title"] for t in done["results"]], ["finished one"])
        still_open = self.api.get("/api/tasks/?done=false").json()
        self.assertEqual([t["title"] for t in still_open["results"]], ["open one"])

    def test_update_and_delete(self):
        task = Task.objects.create(title="write tests")
        patched = self.api.patch(f"/api/tasks/{task.id}/", {"done": True}, format="json")
        self.assertEqual(patched.status_code, 200)
        self.assertTrue(Task.objects.get(id=task.id).done)
        deleted = self.api.delete(f"/api/tasks/{task.id}/")
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(Task.objects.filter(id=task.id).exists())

    def test_read_only_fields_cannot_be_set(self):
        response = self.api.post("/api/tasks/", {"title": "x", "id": 999, "created_at": "2000-01-01T00:00:00Z"}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertNotEqual(response.json()["id"], 999)
        self.assertFalse(response.json()["created_at"].startswith("2000"))
