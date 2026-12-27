from django.apps import apps
from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import Resolver404, resolve


@override_settings(ROOT_URLCONF="EatHub.urls")
class ProductionDotInstallationTests(SimpleTestCase):
    def test_dot_app_is_installed_in_shared_deployment_settings(self):
        self.assertIn("oauth2_provider", settings.INSTALLED_APPS)
        self.assertTrue(apps.is_installed("oauth2_provider"))

    def test_oauth_protocol_routes_remain_unmounted(self):
        self.assertEqual(settings.ROOT_URLCONF, "EatHub.urls")
        for path in (
            "/o/authorize/",
            "/o/token/",
            "/o/revoke_token/",
            "/.well-known/oauth-authorization-server",
        ):
            with self.subTest(path=path):
                with self.assertRaises(Resolver404):
                    resolve(path)
