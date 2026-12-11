from django.contrib import admin
from django.test import RequestFactory, SimpleTestCase

from accounts.admin import BusinessAdmin
from accounts.models import Business


class BusinessAdminLifecycleTests(SimpleTestCase):
    def test_business_active_flag_is_read_only_until_lifecycle_service_exists(self):
        model_admin = BusinessAdmin(Business, admin.site)
        request = RequestFactory().get("/admin/accounts/business/")
        self.assertIn("is_active", model_admin.get_readonly_fields(request))
