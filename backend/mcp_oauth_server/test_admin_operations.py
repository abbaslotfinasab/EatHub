from django.apps import apps


# The main EatHub settings intentionally keep the OAuth spike app uninstalled.
# These admin tests run only under the isolated OAuth settings used by its CI job.
if apps.is_installed("mcp_oauth_server"):
    from types import SimpleNamespace
    from unittest.mock import patch
    
    from django.contrib import admin
    from django.core.exceptions import PermissionDenied
    from django.test import RequestFactory, SimpleTestCase, override_settings
    from django.urls import path
    
    from mcp_oauth_server.admin import (
        OAuthSigningKeyAdmin,
        OAuthSigningKeyAuditEventAdmin,
        OAuthSigningKeyRotationAuditEventAdmin,
        RootKeyOperationForm,
    )
    from mcp_oauth_server.models import (
        OAuthSigningKey,
        OAuthSigningKeyAuditEvent,
        OAuthSigningKeyRotationAuditEvent,
    )
    
    
    urlpatterns = [path("admin/", admin.site.urls)]
    
    
    class RootKeyOperationFormTests(SimpleTestCase):
        def test_verification_requires_exact_confirmation_phrase(self):
            form = RootKeyOperationForm(data={
                "operation": "verify",
                "confirmation": "VERIFY SIGNING KEYS",
            })
            self.assertTrue(form.is_valid(), form.errors)
    
        def test_rotation_requires_distinct_versions_and_exact_confirmation(self):
            form = RootKeyOperationForm(data={
                "operation": "rotate",
                "source_root_key_version": "1",
                "target_root_key_version": "1",
                "confirmation": "ROTATE SIGNING KEYS",
            })
            self.assertFalse(form.is_valid())
            self.assertIn("target_root_key_version", form.errors)
    
        def test_rotation_rejects_missing_versions(self):
            form = RootKeyOperationForm(data={
                "operation": "rotate",
                "confirmation": "ROTATE SIGNING KEYS",
            })
            self.assertFalse(form.is_valid())
            self.assertIn("source_root_key_version", form.errors)
            self.assertIn("target_root_key_version", form.errors)
    
        def test_wrong_confirmation_is_rejected(self):
            form = RootKeyOperationForm(data={
                "operation": "rotate",
                "source_root_key_version": "1",
                "target_root_key_version": "2",
                "confirmation": "yes",
            })
            self.assertFalse(form.is_valid())
            self.assertIn("confirmation", form.errors)
    
    
    @override_settings(ROOT_URLCONF="mcp_oauth_server.test_admin_operations")
    class OAuthSigningKeyAdminOperationTests(SimpleTestCase):
        def setUp(self):
            self.factory = RequestFactory()
            self.model_admin = OAuthSigningKeyAdmin(OAuthSigningKey, admin_site=admin.site)
    
        def make_request(self, method="get", data=None, allowed=True):
            request = (
                self.factory.post("/admin/mcp_oauth_server/oauthsigningkey/root-key-operations/", data or {})
                if method == "post"
                else self.factory.get("/admin/mcp_oauth_server/oauthsigningkey/root-key-operations/")
            )
            request.user = SimpleNamespace(
                is_authenticated=True,
                is_staff=True,
                is_active=True,
                is_superuser=False,
                get_username=lambda: "test-operator",
                has_usable_password=lambda: True,
                has_module_perms=lambda app_label: app_label == "mcp_oauth_server",
                has_perm=lambda permission: allowed and permission == "mcp_oauth_server.manage_oauth_signing_keys",
            )
            request._cached_user = request.user
            request.session = {}
            return request
    
        def test_admin_change_form_never_exposes_encrypted_private_key(self):
            request = self.make_request(allowed=True)
            form_class = self.model_admin.get_form(request)
            self.assertNotIn("encrypted_private_key", form_class.base_fields)
            self.assertNotIn("encrypted_private_key", self.model_admin.get_readonly_fields(request))
    
        def test_dedicated_operator_permission_grants_read_only_model_access(self):
            request = self.make_request(allowed=True)
            self.assertTrue(self.model_admin.has_view_permission(request))
            self.assertTrue(self.model_admin.has_change_permission(request))
            self.assertFalse(self.model_admin.has_add_permission(request))
            self.assertFalse(self.model_admin.has_delete_permission(request))
    
        def test_operator_can_read_audit_models_but_cannot_mutate_them(self):
            request = self.make_request(allowed=True)
            for model, admin_class in (
                (OAuthSigningKeyAuditEvent, OAuthSigningKeyAuditEventAdmin),
                (OAuthSigningKeyRotationAuditEvent, OAuthSigningKeyRotationAuditEventAdmin),
            ):
                model_admin = admin_class(model, admin_site=admin.site)
                self.assertTrue(model_admin.has_view_permission(request))
                self.assertTrue(model_admin.has_change_permission(request))
                self.assertFalse(model_admin.has_add_permission(request))
                self.assertFalse(model_admin.has_delete_permission(request))
    
        def test_view_rejects_user_without_dedicated_permission(self):
            request = self.make_request(allowed=False)
            self.assertFalse(self.model_admin.has_module_permission(request))
            self.assertFalse(self.model_admin.has_view_permission(request))
            self.assertFalse(self.model_admin.has_change_permission(request))
            for model, admin_class in (
                (OAuthSigningKeyAuditEvent, OAuthSigningKeyAuditEventAdmin),
                (OAuthSigningKeyRotationAuditEvent, OAuthSigningKeyRotationAuditEventAdmin),
            ):
                model_admin = admin_class(model, admin_site=admin.site)
                self.assertFalse(model_admin.has_module_permission(request))
                self.assertFalse(model_admin.has_view_permission(request))
            with self.assertRaises(PermissionDenied):
                self.model_admin.root_key_operations(request)
    
        @patch("mcp_oauth_server.admin.verify_signing_key_ring", return_value={
            "verified_retained_rows": 2,
            "empty_revoked_tombstones": 1,
            "root_key_version_counts": {1: 2},
            "status_counts": {"active": 1, "revoked": 1, "retired": 1},
        })
        @patch.object(OAuthSigningKeyAdmin, "message_user")
        def test_post_runs_read_only_verification_as_authenticated_actor(self, message_user, verify):
            request = self.make_request("post", {
                "operation": "verify",
                "confirmation": "VERIFY SIGNING KEYS",
            })
            response = self.model_admin.root_key_operations(request)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Location"], "/admin/mcp_oauth_server/oauthsigningkey/root-key-operations/")
            verify.assert_called_once_with(actor=request.user)
    
        @patch("mcp_oauth_server.admin.reencrypt_signing_keys_for_root_rotation", return_value={
            "source_root_key_version": 1,
            "target_root_key_version": 2,
            "changed_key_count": 3,
        })
        @patch.object(OAuthSigningKeyAdmin, "message_user")
        def test_post_runs_rotation_with_versions_and_authenticated_actor(self, message_user, rotate):
            request = self.make_request("post", {
                "operation": "rotate",
                "source_root_key_version": "1",
                "target_root_key_version": "2",
                "confirmation": "ROTATE SIGNING KEYS",
            })
            response = self.model_admin.root_key_operations(request)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Location"], "/admin/mcp_oauth_server/oauthsigningkey/root-key-operations/")
            rotate.assert_called_once_with(
                actor=request.user,
                source_root_key_version=1,
                target_root_key_version=2,
            )
    
        @patch("mcp_oauth_server.admin.reencrypt_signing_keys_for_root_rotation")
        @patch.object(OAuthSigningKeyAdmin, "message_user")
        def test_invalid_confirmation_never_invokes_rotation(self, message_user, rotate):
            request = self.make_request("post", {
                "operation": "rotate",
                "source_root_key_version": "1",
                "target_root_key_version": "2",
                "confirmation": "ROTATE",
            })
            response = self.model_admin.root_key_operations(request)
            self.assertEqual(response.status_code, 200)
            rotate.assert_not_called()
            self.assertIn(b"confirmation", response.content)

    
        @patch("mcp_oauth_server.admin.reencrypt_signing_keys_for_root_rotation", side_effect=RuntimeError("private failure detail"))
        @patch.object(OAuthSigningKeyAdmin, "message_user")
        def test_failed_rotation_uses_post_redirect_get(self, message_user, rotate):
            request = self.make_request("post", {
                "operation": "rotate",
                "source_root_key_version": "1",
                "target_root_key_version": "2",
                "confirmation": "ROTATE SIGNING KEYS",
            })
            response = self.model_admin.root_key_operations(request)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Location"], "/admin/mcp_oauth_server/oauthsigningkey/root-key-operations/")
            rotate.assert_called_once()
    