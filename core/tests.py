from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.test import RequestFactory, TestCase

from core.middleware import OrganizationMiddleware
from organizations.models import Organization


class OrganizationMiddlewareCacheTests(TestCase):
    def test_recreated_slug_does_not_reuse_deleted_organization(self):
        cache.clear()
        org = Organization.objects.create(name="Primera", slug="conectando-empleo")
        middleware = OrganizationMiddleware(lambda request: None)
        request = RequestFactory().get("/", HTTP_X_TENANT=org.slug)
        request.user = AnonymousUser()
        middleware.process_request(request)
        self.assertEqual(request.current_organization.id, org.id)

        stale_id = org.id
        org.delete()
        replacement = Organization.objects.create(name="Nueva", slug="conectando-empleo")
        again = RequestFactory().get("/", HTTP_X_TENANT=replacement.slug)
        again.user = AnonymousUser()
        middleware.process_request(again)

        self.assertEqual(again.current_organization.id, replacement.id)
        self.assertNotEqual(again.current_organization.id, stale_id)
