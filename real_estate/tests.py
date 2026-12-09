"""API de bienes raíces: publicación, visibilidad, renovación y contacto."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from organizations.models import Organization
from real_estate.models import RealEstateOffer

User = get_user_model()
API = "/api/v1"
TENANT = "conectando-empleo"


class RealEstateAPITests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name="CordobaTech Test", slug=TENANT)
        self.other_org = Organization.objects.create(name="Otra", slug="otra-org")
        self.manager = User.objects.create_user(
            email="manager-re@test.com",
            username="manager_re",
            password="TestPass123!",
            organization=self.org,
            role="manager",
            company_name="Inmobiliaria Test",
            credits=100,
            user_type="company",
        )
        self.buyer = User.objects.create_user(
            email="buyer-re@test.com",
            username="buyer_re",
            password="TestPass123!",
            organization=self.org,
            role="user",
            credits=10,
        )
        self.client.credentials(HTTP_X_TENANT=TENANT)

    def _offer(self, **overrides):
        data = {
            "organization": self.org,
            "posted_by": self.manager,
            "title": "Casa centro",
            "description": "Casa de dos plantas",
            "price": Decimal("250000000.00"),
            "location": "Montelíbano",
            "category": "sale",
            "property_type": "house",
            "contact_phone": "3000000000",
            "expires_at": timezone.now() + timedelta(days=20),
            "moderation_status": "approved",
            "is_active": True,
        }
        data.update(overrides)
        return RealEstateOffer.objects.create(**data)

    def test_create_returns_id_and_charges_credits(self):
        self.client.force_authenticate(self.manager)
        res = self.client.post(
            f"{API}/real-estate/offers/",
            {
                "title": "Apto norte",
                "description": "Apartamento nuevo",
                "price": "180000000",
                "currency": "COP",
                "location": "Montelíbano",
                "category": "sale",
                "property_type": "apartment",
                "image": "https://cdn.example.com/apto.jpg",
                "contact_phone": "3001112233",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertTrue(res.data.get("id"))
        self.assertEqual(res.data["image"], "https://cdn.example.com/apto.jpg")
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.credits, 95)
        offer = RealEstateOffer.objects.get(pk=res.data["id"])
        self.assertEqual(offer.image_url, "https://cdn.example.com/apto.jpg")
        self.assertEqual(offer.images, ["https://cdn.example.com/apto.jpg"])
        self.assertGreater(offer.expires_at, timezone.now() + timedelta(days=29))

    def test_create_accepts_gallery_and_syncs_cover(self):
        self.client.force_authenticate(self.manager)
        gallery = [
            f"https://cdn.example.com/foto{i}.jpg" for i in range(1, 4)
        ]
        res = self.client.post(
            f"{API}/real-estate/offers/",
            {
                "title": "Casa con galería",
                "description": "Tres fotos",
                "price": "220000000",
                "currency": "COP",
                "location": "Montelíbano",
                "category": "sale",
                "property_type": "house",
                "images": gallery,
                "contact_phone": "3001112233",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(res.data["images"], gallery)
        self.assertEqual(res.data["image"], gallery[0])
        offer = RealEstateOffer.objects.get(pk=res.data["id"])
        self.assertEqual(offer.images, gallery)
        self.assertEqual(offer.image_url, gallery[0])

    def test_create_rejects_more_than_five_images(self):
        self.client.force_authenticate(self.manager)
        too_many = [f"https://cdn.example.com/x{i}.jpg" for i in range(6)]
        res = self.client.post(
            f"{API}/real-estate/offers/",
            {
                "title": "Demasiadas fotos",
                "description": "Debe fallar",
                "price": "100000000",
                "location": "Montelíbano",
                "category": "sale",
                "property_type": "apartment",
                "images": too_many,
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST, res.data)
        payload = str(res.data).lower()
        self.assertIn("images", payload)
        self.assertIn("máximo 5", payload)

    def test_create_rejects_insufficient_credits(self):
        self.manager.credits = 2
        self.manager.save(update_fields=["credits"])
        self.client.force_authenticate(self.manager)
        res = self.client.post(
            f"{API}/real-estate/offers/",
            {
                "title": "Lote",
                "description": "Terreno",
                "price": "50000000",
                "location": "Montelíbano",
                "category": "sale",
                "property_type": "lot",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST, res.data)
        self.assertEqual(RealEstateOffer.objects.count(), 0)

    def test_public_list_hides_expired_and_unapproved(self):
        visible = self._offer(title="Visible")
        self._offer(title="Expirada", expires_at=timezone.now() - timedelta(days=1))
        self._offer(title="Pendiente", moderation_status="pendiente_revision")
        self._offer(title="Oculta", is_active=False)

        res = self.client.get(f"{API}/real-estate/offers/")
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        titles = [row["title"] for row in res.data["results"]]
        self.assertEqual(titles, ["Visible"])
        self.assertEqual(res.data["results"][0]["id"], str(visible.id))

    def test_show_expired_and_my_offers_do_not_leak_moderation(self):
        self._offer(title="Pendiente", moderation_status="pendiente_revision")
        self._offer(title="Rechazada", moderation_status="rejected", is_active=False)

        leaked = self.client.get(f"{API}/real-estate/offers/?my_offers=true&show_expired=true")
        self.assertEqual(leaked.status_code, status.HTTP_200_OK, leaked.data)
        self.assertEqual(leaked.data["results"], [])

        expired = self._offer(title="Expirada ok", expires_at=timezone.now() - timedelta(hours=2))
        shown = self.client.get(f"{API}/real-estate/offers/?show_expired=true")
        titles = [row["title"] for row in shown.data["results"]]
        self.assertIn("Expirada ok", titles)
        self.assertNotIn("Pendiente", titles)
        self.assertEqual(str(expired.id), next(row["id"] for row in shown.data["results"] if row["title"] == "Expirada ok"))

    def test_owner_can_open_edit_and_renew_expired_listing(self):
        offer = self._offer(title="Venció", expires_at=timezone.now() - timedelta(days=2))
        self.client.force_authenticate(self.manager)

        detail = self.client.get(f"{API}/real-estate/offers/{offer.id}/")
        self.assertEqual(detail.status_code, status.HTTP_200_OK, detail.data)
        self.assertTrue(detail.data["is_expired"])
        self.assertEqual(detail.data["contact_phone"], "3000000000")

        anon = APIClient()
        anon.credentials(HTTP_X_TENANT=TENANT)
        hidden = anon.get(f"{API}/real-estate/offers/{offer.id}/")
        self.assertEqual(hidden.status_code, status.HTTP_404_NOT_FOUND)

        renewed = self.client.post(f"{API}/real-estate/offers/{offer.id}/renew/")
        self.assertEqual(renewed.status_code, status.HTTP_200_OK, renewed.data)
        offer.refresh_from_db()
        self.assertFalse(offer.is_expired)
        self.assertTrue(offer.is_active)

    def test_renew_rejects_listing_with_more_than_five_days(self):
        offer = self._offer(expires_at=timezone.now() + timedelta(days=12))
        self.client.force_authenticate(self.manager)
        res = self.client.post(f"{API}/real-estate/offers/{offer.id}/renew/")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST, res.data)

    def test_owner_can_renew_within_five_days_and_delete(self):
        offer = self._offer(expires_at=timezone.now() + timedelta(days=4))
        self.client.force_authenticate(self.manager)
        res = self.client.post(f"{API}/real-estate/offers/{offer.id}/renew/")
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)

        deleted = self.client.delete(f"{API}/real-estate/offers/{offer.id}/")
        self.assertEqual(deleted.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(RealEstateOffer.objects.filter(pk=offer.id).exists())

    def test_my_offers_includes_expired_for_manager(self):
        offer = self._offer(title="Mia vencida", expires_at=timezone.now() - timedelta(days=3))
        self.client.force_authenticate(self.manager)
        res = self.client.get(f"{API}/real-estate/offers/my_offers/")
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        ids = [row["id"] for row in res.data["results"]]
        self.assertIn(str(offer.id), ids)

        self.client.force_authenticate(self.buyer)
        forbidden = self.client.get(f"{API}/real-estate/offers/my_offers/")
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

    def test_organization_filter_accepts_slug(self):
        self._offer(title="En tenant")
        self._offer(
            title="Otra org",
            organization=self.other_org,
        )
        res = self.client.get(f"{API}/real-estate/offers/?organization={TENANT}")
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        titles = [row["title"] for row in res.data["results"]]
        self.assertEqual(titles, ["En tenant"])

    def test_buyer_can_start_chat_on_visible_listing(self):
        offer = self._offer()
        self.client.force_authenticate(self.buyer)
        res = self.client.post(
            f"{API}/messaging/conversations/start-real-estate/",
            {"offer_id": str(offer.id), "initial_message": "¿Sigue disponible?"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(res.data["conversation_type"], "real_estate")

    def test_empty_contact_message_reaches_owner_and_reuses_thread(self):
        from messaging.models import ConversationParticipant, Message

        offer = self._offer(title="Casa centro")
        self.client.force_authenticate(self.buyer)
        res = self.client.post(
            f"{API}/messaging/conversations/start-real-estate/",
            {"offer_id": str(offer.id), "initial_message": "   "},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        conv_id = res.data["id"]
        body = Message.objects.get(conversation_id=conv_id).body
        self.assertIn(
            "Hola, estoy interesado en esta propiedad. ¿Podríamos agendar una visita?",
            body,
        )
        self.assertIn("Casa centro", body)

        owner = ConversationParticipant.objects.get(
            conversation_id=conv_id,
            user=self.manager,
        )
        self.assertEqual(owner.unread_count, 1)

        self.client.force_authenticate(self.manager)
        inbox = self.client.get(f"{API}/messaging/conversations/")
        self.assertEqual(inbox.status_code, status.HTTP_200_OK, inbox.data)
        ids = [row["id"] for row in inbox.data["results"]]
        self.assertIn(str(conv_id), ids)
        unread = self.client.get(f"{API}/messaging/conversations/unread-count/")
        self.assertGreaterEqual(unread.data["unread_count"], 1)

        self.client.force_authenticate(self.buyer)
        again = self.client.post(
            f"{API}/messaging/conversations/start-real-estate/",
            {"offer_id": str(offer.id), "initial_message": "Quiero verla mañana"},
            format="json",
        )
        self.assertEqual(again.status_code, status.HTTP_200_OK, again.data)
        self.assertEqual(str(again.data["id"]), str(conv_id))
        self.assertEqual(Message.objects.filter(conversation_id=conv_id).count(), 2)
        owner.refresh_from_db()
        self.assertEqual(owner.unread_count, 2)

    def test_messages_are_chronological_and_after_is_incremental(self):
        from messaging.models import Message

        offer = self._offer(title="Orden chat")
        self.client.force_authenticate(self.buyer)
        started = self.client.post(
            f"{API}/messaging/conversations/start-real-estate/",
            {"offer_id": str(offer.id), "initial_message": "Primero"},
            format="json",
        )
        self.assertEqual(started.status_code, status.HTTP_201_CREATED, started.data)
        conv_id = started.data["id"]
        second = self.client.post(
            f"{API}/messaging/conversations/{conv_id}/send/",
            {"body": "Segundo"},
            format="json",
        )
        self.assertEqual(second.status_code, status.HTTP_201_CREATED, second.data)

        listed = self.client.get(f"{API}/messaging/conversations/{conv_id}/messages/")
        self.assertEqual(listed.status_code, status.HTTP_200_OK, listed.data)
        bodies = [row["body"] for row in listed.data["results"]]
        self.assertEqual(len(bodies), 2)
        self.assertTrue(bodies[0].startswith("Primero"), bodies[0])
        self.assertEqual(bodies[1], "Segundo")

        first = Message.objects.get(conversation_id=conv_id, body__startswith="Primero")
        newer = self.client.get(
            f"{API}/messaging/conversations/{conv_id}/messages/",
            {"after_id": str(first.id)},
        )
        self.assertEqual(newer.status_code, status.HTTP_200_OK, newer.data)
        self.assertEqual([row["body"] for row in newer.data["results"]], ["Segundo"])

    def test_open_chat_clears_bell_for_that_thread(self):
        from notifications.models import Notification

        offer = self._offer(title="Casa alerta")
        self.client.force_authenticate(self.buyer)
        started = self.client.post(
            f"{API}/messaging/conversations/start-real-estate/",
            {"offer_id": str(offer.id), "initial_message": "Hola"},
            format="json",
        )
        self.assertEqual(started.status_code, status.HTTP_201_CREATED, started.data)
        conv_id = str(started.data["id"])

        self.client.force_authenticate(self.manager)
        bell = self.client.get(f"{API}/notifications/unread-count/")
        self.assertEqual(bell.status_code, status.HTTP_200_OK, bell.data)
        self.assertGreaterEqual(bell.data["unread_count"], 1)
        note = Notification.objects.get(
            user=self.manager,
            type="chat_message",
            extra_data__conversation_id=conv_id,
        )
        self.assertIsNone(note.read_at)

        opened = self.client.get(f"{API}/messaging/conversations/{conv_id}/messages/")
        self.assertEqual(opened.status_code, status.HTTP_200_OK, opened.data)
        note.refresh_from_db()
        self.assertIsNotNone(note.read_at)
        bell = self.client.get(f"{API}/notifications/unread-count/")
        self.assertEqual(bell.data["unread_count"], 0)
        messages_badge = self.client.get(f"{API}/messaging/conversations/unread-count/")
        self.assertEqual(messages_badge.data["unread_count"], 0)

        self.client.force_authenticate(self.buyer)
        follow_up = self.client.post(
            f"{API}/messaging/conversations/{conv_id}/send/",
            {"body": "Sigo en el chat"},
            format="json",
        )
        self.assertEqual(follow_up.status_code, status.HTTP_201_CREATED, follow_up.data)

        self.client.force_authenticate(self.manager)
        self.assertFalse(
            Notification.objects.filter(
                user=self.manager,
                type="chat_message",
                read_at__isnull=True,
            ).exists()
        )
        bell = self.client.get(f"{API}/notifications/unread-count/")
        self.assertEqual(bell.data["unread_count"], 0)

    def test_buyer_cannot_chat_about_hidden_listing(self):
        offer = self._offer(moderation_status="pendiente_revision", is_active=False)
        self.client.force_authenticate(self.buyer)
        res = self.client.post(
            f"{API}/messaging/conversations/start-real-estate/",
            {"offer_id": str(offer.id), "initial_message": "Hola"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND, res.data)
