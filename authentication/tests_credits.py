"""Exoneración de créditos: saldo ilimitado y Super Admin L1/L2."""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from authentication.credits import can_bypass_credit_check, charge_credits
from organizations.models import Organization

User = get_user_model()
API = "/api/v1"
TENANT = "conectando-empleo"


class CreditBypassTests(TestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name="Org Credits", slug=TENANT)

    def _user(self, **kwargs):
        defaults = {
            "email": "u@test.com",
            "username": "u_test",
            "password": "TestPass123!",
            "organization": self.org,
            "role": "manager",
            "credits": 0,
            "user_type": "company",
        }
        defaults.update(kwargs)
        password = defaults.pop("password")
        email = defaults.pop("email")
        username = defaults.pop("username")
        return User.objects.create_user(
            email=email, username=username, password=password, **defaults
        )

    def test_can_bypass_unlimited_flag(self):
        user = self._user(is_unlimited_credits=True, credits=0)
        self.assertTrue(user.has_unlimited_credits)
        self.assertTrue(can_bypass_credit_check(user))
        self.assertEqual(charge_credits(user, 5, "fail"), 0)

    def test_can_bypass_superuser(self):
        user = User.objects.create_superuser(
            email="root@platform.com",
            username="root",
            password="TestPass123!",
        )
        user.credits = 0
        user.save(update_fields=["credits"])
        self.assertTrue(can_bypass_credit_check(user))
        self.assertEqual(charge_credits(user, 5, "fail"), 0)

    def test_can_bypass_admin_level_1_and_2(self):
        l1 = self._user(
            email="l1@test.com",
            username="l1",
            admin_level=1,
            credits=0,
            is_unlimited_credits=False,
        )
        l2 = self._user(
            email="l2@test.com",
            username="l2",
            admin_level=2,
            credits=0,
            is_unlimited_credits=False,
        )
        self.assertTrue(can_bypass_credit_check(l1))
        self.assertTrue(can_bypass_credit_check(l2))
        self.assertEqual(charge_credits(l1, 5, "fail"), 0)
        self.assertEqual(charge_credits(l2, 5, "fail"), 0)

    def test_regular_user_is_charged(self):
        user = self._user(credits=10, is_unlimited_credits=False)
        self.assertFalse(can_bypass_credit_check(user))
        self.assertEqual(charge_credits(user, 5, "fail"), 5)
        user.refresh_from_db()
        self.assertEqual(user.credits, 5)

    def test_regular_user_insufficient_raises(self):
        user = self._user(credits=2)
        with self.assertRaises(ValidationError):
            charge_credits(user, 5, "sin saldo")

    def test_real_estate_create_with_unlimited_and_zero_balance(self):
        user = self._user(
            email="re@test.com",
            username="re_mgr",
            is_unlimited_credits=True,
            credits=0,
        )
        client = APIClient()
        client.credentials(HTTP_X_TENANT=TENANT)
        client.force_authenticate(user=user)
        res = client.post(
            f"{API}/real-estate/offers/",
            {
                "title": "Casa ilimitada",
                "description": "Sin saldo numérico",
                "price": "100000000",
                "location": "Montelíbano",
                "category": "sale",
                "property_type": "house",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.data)
        user.refresh_from_db()
        self.assertEqual(user.credits, 0)

    def test_real_estate_create_with_super_admin_l2_zero_balance(self):
        user = self._user(
            email="l2re@test.com",
            username="l2re",
            admin_level=2,
            role="admin",
            credits=0,
            is_unlimited_credits=False,
        )
        client = APIClient()
        client.credentials(HTTP_X_TENANT=TENANT)
        client.force_authenticate(user=user)
        res = client.post(
            f"{API}/real-estate/offers/",
            {
                "title": "Apto L2",
                "description": "Admin nivel 2",
                "price": "90000000",
                "location": "Montelíbano",
                "category": "rent",
                "property_type": "apartment",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.data)
        user.refresh_from_db()
        self.assertEqual(user.credits, 0)
