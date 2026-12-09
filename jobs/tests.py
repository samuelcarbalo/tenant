"""Flujos de empleos: listado, publicación, permisos y postulaciones."""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from jobs.models import JobOffer
from notifications.models import Notification
from organizations.models import Organization

User = get_user_model()
API = "/api/v1/jobs"
TENANT = "conectando-empleo"


class JobsAPITests(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="CordobaTech Test", slug=TENANT)
        self.other_org = Organization.objects.create(name="Otra", slug="otra-org")
        self.manager = User.objects.create_user(
            email="manager-jobs@test.com",
            username="manager_jobs",
            password="TestPass123!",
            organization=self.org,
            role="manager",
            company_name="Inmobiliaria Test",
            credits=20,
            user_type="company",
        )
        self.other_manager = User.objects.create_user(
            email="other-jobs@test.com",
            username="other_jobs",
            password="TestPass123!",
            organization=self.other_org,
            role="manager",
            company_name="Otra Empresa",
            credits=20,
            user_type="company",
        )
        self.candidate = User.objects.create_user(
            email="candidate-jobs@test.com",
            username="candidate_jobs",
            password="TestPass123!",
            organization=self.org,
            role="user",
            credits=0,
        )
        self.super_admin = User.objects.create_user(
            email="admin-jobs@test.com",
            username="admin_jobs",
            password="TestPass123!",
            organization=self.org,
            role="admin",
            company_name="Inmobiliaria Test",
            credits=0,
            is_superuser=True,
            admin_level=1,
        )
        from django.core.cache import cache
        cache.clear()
        self.client.credentials(HTTP_X_TENANT=TENANT)

    def _payload(self, **overrides):
        data = {
            "title": "Cocinero",
            "description": "Cocina del día en Montelíbano",
            "requirements": "Experiencia de un año",
            "location": "Montelíbano",
            "remote": False,
            "job_type": "full_time",
            "category": "Servicios",
            "salary_min": "1200000.00",
            "salary_max": "1800000.00",
            "skills": ["cocina"],
            "benefits": ["almuerzo"],
        }
        data.update(overrides)
        return data

    def _create_offer(self, user=None, credits_before=None, **overrides):
        actor = user or self.manager
        self.client.force_authenticate(actor)
        response = self.client.post(f"{API}/offers/", self._payload(**overrides), format="json")
        return response

    def test_timezone_is_bogota(self):
        self.assertEqual(settings.TIME_ZONE, "America/Bogota")
        self.assertTrue(settings.USE_TZ)
        self.assertEqual(timezone.get_current_timezone_name(), "America/Bogota")

    def test_public_list_hides_expired_paused_and_unapproved(self):
        live = self._create_offer()
        self.assertEqual(live.status_code, status.HTTP_201_CREATED, live.data)
        live_id = live.data["id"]

        JobOffer.objects.create(
            organization=self.org,
            posted_by=self.manager,
            title="Vencida",
            company_name="Inmobiliaria Test",
            description="Ya no",
            location="Montelíbano",
            expires_at=timezone.now() - timedelta(days=1),
            moderation_status="approved",
            is_active=True,
        )
        JobOffer.objects.create(
            organization=self.org,
            posted_by=self.manager,
            title="Pausada",
            company_name="Inmobiliaria Test",
            description="Pausa",
            location="Ayapel",
            expires_at=timezone.now() + timedelta(days=10),
            moderation_status="approved",
            is_active=False,
        )
        JobOffer.objects.create(
            organization=self.org,
            posted_by=self.manager,
            title="Oculta",
            company_name="Inmobiliaria Test",
            description="Moderación",
            location="Montelíbano",
            expires_at=timezone.now() + timedelta(days=10),
            moderation_status="pendiente_revision",
            is_active=True,
        )
        self._create_offer(title="Diseñador", category="Marketing", job_type="freelance", location="Medellín")

        self.client.force_authenticate(user=None)
        listed = self.client.get(f"{API}/offers/")
        self.assertEqual(listed.status_code, status.HTTP_200_OK, listed.data)
        titles = [row["title"] for row in listed.data["results"]]
        self.assertIn("Cocinero", titles)
        self.assertNotIn("Vencida", titles)
        self.assertNotIn("Pausada", titles)
        self.assertNotIn("Oculta", titles)

        by_type = self.client.get(f"{API}/offers/", {"job_type": "freelance", "category": "Marketing"})
        self.assertEqual(by_type.status_code, status.HTTP_200_OK, by_type.data)
        self.assertEqual([row["title"] for row in by_type.data["results"]], ["Diseñador"])

        by_place = self.client.get(f"{API}/offers/", {"location": "Montel", "search": "Cocinero"})
        self.assertEqual(by_place.status_code, status.HTTP_200_OK, by_place.data)
        self.assertEqual([row["title"] for row in by_place.data["results"]], ["Cocinero"])

        by_salary = self.client.get(f"{API}/offers/", {"salary_min": "1500000", "salary_max": "no-es-numero"})
        self.assertEqual(by_salary.status_code, status.HTTP_200_OK, by_salary.data)
        self.assertIn(live_id, [row["id"] for row in by_salary.data["results"]])

        page = self.client.get(f"{API}/offers/", {"page": 1, "page_size": 1, "ordering": "-posted_at"})
        self.assertEqual(page.status_code, status.HTTP_200_OK, page.data)
        self.assertEqual(len(page.data["results"]), 1)
        self.assertGreaterEqual(page.data["count"], 2)
        self.assertIn("total_pages", page.data)

    def test_detail_returns_frontend_fields_and_404(self):
        created = self._create_offer()
        offer_id = created.data["id"]
        self.client.force_authenticate(self.candidate)
        detail = self.client.get(f"{API}/offers/{offer_id}/")
        self.assertEqual(detail.status_code, status.HTTP_200_OK, detail.data)
        for field in (
            "title",
            "description",
            "requirements",
            "salary_min",
            "salary_max",
            "location",
            "expires_at",
            "is_active",
            "company_name",
            "posted_by",
            "can_apply",
            "has_applied",
            "views_count",
        ):
            self.assertIn(field, detail.data)
        self.assertEqual(detail.data["company_name"], "Inmobiliaria Test")
        self.assertTrue(detail.data["can_apply"])
        self.assertFalse(detail.data["has_applied"])
        self.assertEqual(detail.data["views_count"], 1)

        missing = self.client.get(f"{API}/offers/{uuid.uuid4()}/")
        self.assertEqual(missing.status_code, status.HTTP_404_NOT_FOUND)

    def test_create_charges_credits_and_blocks_without_balance(self):
        created = self._create_offer()
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.credits, 15)
        offer = JobOffer.objects.get(pk=created.data["id"])
        self.assertGreater(offer.expires_at, timezone.now())

        self.manager.credits = 4
        self.manager.save(update_fields=["credits"])
        denied = self._create_offer(title="Sin saldo")
        self.assertEqual(denied.status_code, status.HTTP_400_BAD_REQUEST, denied.data)
        self.assertFalse(JobOffer.objects.filter(title="Sin saldo").exists())

        self.candidate.credits = 100
        self.candidate.save(update_fields=["credits"])
        self.client.force_authenticate(self.candidate)
        forbidden = self.client.post(f"{API}/offers/", self._payload(title="No manager"), format="json")
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

        exempt = self._create_offer(user=self.super_admin, title="Admin ilimitado")
        self.assertEqual(exempt.status_code, status.HTTP_201_CREATED, exempt.data)
        self.super_admin.refresh_from_db()
        self.assertEqual(self.super_admin.credits, 0)

        unlimited = User.objects.create_user(
            email="unlimited-jobs@test.com",
            username="unlimited_jobs",
            password="TestPass123!",
            organization=self.org,
            role="manager",
            company_name="Inmobiliaria Test",
            credits=0,
            is_unlimited_credits=True,
        )
        free = self._create_offer(user=unlimited, title="Saldo ilimitado")
        self.assertEqual(free.status_code, status.HTTP_201_CREATED, free.data)
        unlimited.refresh_from_db()
        self.assertEqual(unlimited.credits, 0)

    def test_only_owner_org_or_super_admin_can_edit_or_delete(self):
        created = self._create_offer()
        offer_id = created.data["id"]

        self.client.force_authenticate(self.other_manager)
        denied = self.client.patch(
            f"{API}/offers/{offer_id}/",
            {"title": "Tomada"},
            format="json",
        )
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN, denied.data)

        self.client.force_authenticate(self.candidate)
        removed = self.client.delete(f"{API}/offers/{offer_id}/")
        self.assertEqual(removed.status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(self.manager)
        edited = self.client.patch(
            f"{API}/offers/{offer_id}/",
            {"title": "Cocinero senior", "requirements": "Dos años"},
            format="json",
        )
        self.assertEqual(edited.status_code, status.HTTP_200_OK, edited.data)
        self.assertEqual(edited.data["title"], "Cocinero senior")

        self.client.force_authenticate(self.super_admin)
        paused = self.client.patch(
            f"{API}/offers/{offer_id}/",
            {"description": "Actualizada por admin"},
            format="json",
        )
        self.assertEqual(paused.status_code, status.HTTP_200_OK, paused.data)

        deleted = self.client.delete(f"{API}/offers/{offer_id}/")
        self.assertEqual(deleted.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(JobOffer.objects.filter(pk=offer_id).exists())

    def test_apply_notifies_recruiter_and_blocks_invalid_cases(self):
        created = self._create_offer()
        offer_id = created.data["id"]

        self.client.force_authenticate(self.manager)
        own = self.client.post(
            f"{API}/offers/{offer_id}/apply/",
            {"cover_letter": "Yo mismo"},
            format="json",
        )
        self.assertEqual(own.status_code, status.HTTP_403_FORBIDDEN, own.data)

        self.client.force_authenticate(self.candidate)
        applied = self.client.post(
            f"{API}/offers/{offer_id}/apply/",
            {"cover_letter": "Quiero el puesto"},
            format="json",
        )
        self.assertEqual(applied.status_code, status.HTTP_201_CREATED, applied.data)
        self.assertEqual(applied.data["application"]["status"], "pending")
        self.assertEqual(applied.data["application"]["cover_letter"], "Quiero el puesto")

        offer = JobOffer.objects.get(pk=offer_id)
        self.assertEqual(offer.applications_count, 1)

        from messaging.models import Conversation, Message

        conversation = Conversation.objects.get(object_id=applied.data["application"]["id"])
        self.assertTrue(conversation.participants.filter(user=self.manager).exists())
        self.assertTrue(
            Message.objects.filter(conversation=conversation, body="Quiero el puesto").exists()
        )

        again = self.client.post(
            f"{API}/offers/{offer_id}/apply/",
            {"cover_letter": "Otra vez"},
            format="json",
        )
        self.assertEqual(again.status_code, status.HTTP_400_BAD_REQUEST, again.data)

        paused = JobOffer.objects.create(
            organization=self.org,
            posted_by=self.manager,
            title="Cerrada",
            company_name="Inmobiliaria Test",
            description="No",
            expires_at=timezone.now() + timedelta(days=5),
            is_active=False,
            moderation_status="approved",
        )
        closed = self.client.post(f"{API}/offers/{paused.id}/apply/", {"cover_letter": "Tarde"}, format="json")
        self.assertEqual(closed.status_code, status.HTTP_400_BAD_REQUEST, closed.data)

        expired = JobOffer.objects.create(
            organization=self.org,
            posted_by=self.manager,
            title="Caducada",
            company_name="Inmobiliaria Test",
            description="No",
            expires_at=timezone.now() - timedelta(hours=2),
            is_active=True,
            moderation_status="approved",
        )
        late = self.client.post(f"{API}/offers/{expired.id}/apply/", {"cover_letter": "Tarde"}, format="json")
        self.assertEqual(late.status_code, status.HTTP_400_BAD_REQUEST, late.data)

        missing = self.client.post(
            f"{API}/offers/{uuid.uuid4()}/apply/",
            {"cover_letter": "Nadie"},
            format="json",
        )
        self.assertEqual(missing.status_code, status.HTTP_404_NOT_FOUND)

        detail = self.client.get(f"{API}/offers/{offer_id}/")
        self.assertFalse(detail.data["can_apply"])
        self.assertTrue(detail.data["has_applied"])

    def test_recruiter_manages_candidates_and_applicant_sees_own_list(self):
        created = self._create_offer()
        offer_id = created.data["id"]
        self.client.force_authenticate(self.candidate)
        applied = self.client.post(
            f"{API}/offers/{offer_id}/apply/",
            {"cover_letter": "Disponible de lunes a sábado"},
            format="json",
        )
        application_id = applied.data["application"]["id"]

        self.client.force_authenticate(self.candidate)
        mine = self.client.get(f"{API}/applications/")
        self.assertEqual(mine.status_code, status.HTTP_200_OK, mine.data)
        self.assertEqual([row["id"] for row in mine.data["results"]], [application_id])

        self.client.force_authenticate(self.other_manager)
        hidden = self.client.get(f"{API}/offers/{offer_id}/applicants/")
        self.assertEqual(hidden.status_code, status.HTTP_403_FORBIDDEN)
        blocked = self.client.patch(
            f"{API}/applications/{application_id}/",
            {"status": "rejected"},
            format="json",
        )
        self.assertIn(blocked.status_code, (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND))

        self.client.force_authenticate(self.candidate)
        not_recruiter = self.client.patch(
            f"{API}/applications/{application_id}/",
            {"status": "hired"},
            format="json",
        )
        self.assertEqual(not_recruiter.status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(self.manager)
        applicants = self.client.get(f"{API}/offers/{offer_id}/applicants/")
        self.assertEqual(applicants.status_code, status.HTTP_200_OK, applicants.data)
        self.assertEqual(applicants.data[0]["applicant_email"], self.candidate.email)

        updated = self.client.patch(
            f"{API}/applications/{application_id}/",
            {"status": "shortlisted", "recruiter_notes": "Llamar mañana"},
            format="json",
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK, updated.data)
        self.assertEqual(updated.data["status"], "shortlisted")
        self.assertTrue(
            Notification.objects.filter(
                user=self.candidate,
                type="job_status_change",
            ).exists()
        )

        salary = JobOffer.objects.get(pk=offer_id)
        self.assertEqual(salary.salary_min, Decimal("1200000.00"))
