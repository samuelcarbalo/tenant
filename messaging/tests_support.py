"""Chat de soporte reutilizando conversaciones y notificaciones."""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework import status
from rest_framework.test import APITestCase

from notifications.models import Notification
from organizations.models import Organization

User = get_user_model()
API = "/api/v1/messaging"
TENANT = "conectando-empleo"


class SupportChatAPITests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name="CordobaTech Test", slug=TENANT)
        self.user = User.objects.create_user(
            email="persona@test.com",
            username="persona_soporte",
            password="TestPass123!",
            organization=self.org,
            role="user",
        )
        self.agent = User.objects.create_superuser(
            email="root@test.com",
            username="root_soporte",
            password="TestPass123!",
        )
        self.delegate = User.objects.create_user(
            email="nivel2@test.com",
            username="nivel2_soporte",
            password="TestPass123!",
            organization=self.org,
            role="admin",
            admin_level=2,
            is_staff=True,
        )
        self.client.credentials(HTTP_X_TENANT=TENANT)

    def test_open_reuses_thread_and_assigns_superusers(self):
        self.client.force_authenticate(self.user)
        first = self.client.post(f"{API}/support/open/")
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.data)
        self.assertEqual(first.data["conversation_type"], "support")
        self.assertEqual(first.data["subject"], "Soporte Chéver")

        second = self.client.post(f"{API}/support/open/")
        self.assertEqual(second.status_code, status.HTTP_200_OK, second.data)
        self.assertEqual(second.data["id"], first.data["id"])

        emails = {p["user"]["email"] for p in first.data["participants"]}
        self.assertIn(self.user.email, emails)
        self.assertIn(self.agent.email, emails)
        self.assertIn(self.delegate.email, emails)

    def test_support_message_notifies_agent_and_reply_notifies_user(self):
        self.client.force_authenticate(self.user)
        opened = self.client.post(f"{API}/support/open/")
        conv_id = opened.data["id"]
        sent = self.client.post(
            f"{API}/conversations/{conv_id}/send/",
            {"body": "No puedo publicar una casa"},
            format="json",
        )
        self.assertEqual(sent.status_code, status.HTTP_201_CREATED, sent.data)

        agent_note = Notification.objects.filter(user=self.agent, type="chat_message").first()
        self.assertIsNotNone(agent_note)
        self.assertIn("Nuevo mensaje de soporte", agent_note.message)
        self.assertEqual(agent_note.extra_data["link"], f"/messages/{conv_id}")

        self.client.force_authenticate(self.delegate)
        reply = self.client.post(
            f"{API}/conversations/{conv_id}/send/",
            {"body": "Ya lo revisamos"},
            format="json",
        )
        self.assertEqual(reply.status_code, status.HTTP_201_CREATED, reply.data)
        user_note = Notification.objects.filter(user=self.user, type="chat_message").latest("created_at")
        self.assertIn("Soporte Chéver respondió", user_note.message)

    def test_level2_lists_support_threads_they_did_not_open(self):
        self.client.force_authenticate(self.user)
        opened = self.client.post(f"{API}/support/open/")
        conv_id = opened.data["id"]

        self.client.force_authenticate(self.delegate)
        listed = self.client.get(f"{API}/conversations/", {"type": "support"})
        self.assertEqual(listed.status_code, status.HTTP_200_OK, listed.data)
        ids = [row["id"] for row in listed.data["results"]]
        self.assertIn(conv_id, ids)
        row = next(item for item in listed.data["results"] if item["id"] == conv_id)
        self.assertEqual(row["other_participant"]["email"], self.user.email)

    def test_anonymous_cannot_open_support(self):
        res = self.client.post(f"{API}/support/open/")
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)
