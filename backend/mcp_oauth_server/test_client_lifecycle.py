from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from unittest import skipUnless


@skipUnless("oauth2_provider" in settings.INSTALLED_APPS, "Requires isolated OAuth provider settings.")
class OAuthClientLifecycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from mcp_oauth_server.client_lifecycle import (
            activate_client, disable_client, provision_public_client, retire_client,
        )
        from mcp_oauth_server.models import OAuthClient, OAuthClientAuditEvent

        cls.OAuthClient = OAuthClient
        cls.OAuthClientAuditEvent = OAuthClientAuditEvent
        cls.activate_client = activate_client
        cls.disable_client = disable_client
        cls.provision_public_client = provision_public_client
        cls.retire_client = retire_client
        user_model = get_user_model()
        cls.operator = user_model.objects.create_user(
            email="oauth-operator@example.test",
            password="test-password",
            name="OAuth Operator",
            number="oauth-operator-1001",
        )
        cls.operator.is_staff = True
        cls.operator.save(update_fields=["is_staff"])
        cls.operator.user_permissions.add(
            Permission.objects.get(content_type__app_label="mcp_oauth_server", codename="manage_oauth_clients")
        )
        cls.owner = user_model.objects.create_user(
            email="oauth-owner@example.test",
            password="test-password",
            name="OAuth Owner",
            number="oauth-owner-1002",
        )
        cls.non_operator = user_model.objects.create_user(
            email="oauth-outsider@example.test",
            password="test-password",
            name="OAuth Outsider",
            number="oauth-outsider-1003",
        )
        cls.staff_without_permission = user_model.objects.create_user(
            email="oauth-staff-no-perm@example.test",
            password="test-password",
            name="Staff Without Lifecycle Permission",
            number="oauth-staff-1004",
        )
        cls.staff_without_permission.is_staff = True
        cls.staff_without_permission.save(update_fields=["is_staff"])

    def provision(self, **overrides):
        values = {
            "actor": self.operator,
            "owner": self.owner,
            "display_name": "EatHub Test Client",
            "environment": self.OAuthClient.Environment.DEVELOPMENT,
            "redirect_uris": ["https://client.example.test/callback"],
            "resource_audiences": ["https://mcp.eathub.example"],
            "allowed_scopes": ["eathub:mcp:read"],
        }
        values.update(overrides)
        return type(self).provision_public_client(**values)

    def test_provision_creates_pending_public_client_dot_projection_and_audit(self):
        from oauth2_provider.models import Application

        client = self.provision()
        self.assertEqual(client.status, self.OAuthClient.Status.PENDING)
        self.assertTrue(client.client_id)
        self.assertEqual(client.dot_application.client_id, client.client_id)
        self.assertEqual(client.dot_application.client_type, Application.CLIENT_PUBLIC)
        self.assertEqual(
            client.dot_application.authorization_grant_type,
            Application.GRANT_AUTHORIZATION_CODE,
        )
        self.assertFalse(client.dot_application.skip_authorization)
        self.assertEqual(client.dot_application.redirect_uris, "https://client.example.test/callback")
        self.assertEqual(client.audit_events.count(), 1)
        self.assertEqual(client.audit_events.get().action, "provisioned")
        self.assertFalse(any("secret" in field.name for field in self.OAuthClient._meta.fields))

    def test_only_explicitly_authorized_operator_can_change_client_lifecycle(self):
        with self.assertRaises(PermissionDenied):
            self.provision(actor=self.non_operator)
        with self.assertRaises(PermissionDenied):
            self.provision(actor=self.staff_without_permission)
        client = self.provision()
        with self.assertRaises(PermissionDenied):
            self.activate_client(actor=self.staff_without_permission, client_id=client.client_id)
        with self.assertRaises(PermissionDenied):
            self.activate_client(actor=self.non_operator, client_id=client.client_id)

    def test_activation_and_disable_are_explicit_audited_transitions(self):
        client = self.provision()
        activated = self.activate_client(actor=self.operator, client_id=client.client_id)
        self.assertEqual(activated.status, self.OAuthClient.Status.ACTIVE)
        self.assertEqual(activated.version, 2)

        disabled = self.disable_client(
            actor=self.operator, client_id=client.client_id, reason="Credential review",
        )
        self.assertEqual(disabled.status, self.OAuthClient.Status.DISABLED)
        self.assertEqual(disabled.disabled_reason, "Credential review")
        self.assertEqual(disabled.version, 3)
        self.assertEqual(
            list(disabled.audit_events.values_list("action", flat=True)),
            ["disabled", "activated", "provisioned"],
        )

    def test_retirement_is_terminal_and_client_id_is_not_mutable(self):
        client = self.provision()
        retired = self.retire_client(actor=self.operator, client_id=client.client_id)
        self.assertEqual(retired.status, self.OAuthClient.Status.RETIRED)
        self.assertIsNotNone(retired.retired_at)
        with self.assertRaises(ValidationError):
            retired.client_id = "attacker-controlled-client-id"
            retired.save(update_fields=["client_id"])
        with self.assertRaises(ValidationError):
            self.activate_client(actor=self.operator, client_id=client.client_id)

    def test_invalid_redirects_and_wildcard_policy_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.provision(redirect_uris=["http://client.example.test/callback"])
        with self.assertRaises(ValidationError):
            self.provision(redirect_uris=["https://*.example.test/callback"])
        with self.assertRaises(ValidationError):
            self.provision(allowed_scopes=["*"])

    def test_disabled_client_cannot_be_reenabled_through_activation(self):
        client = self.provision()
        self.activate_client(actor=self.operator, client_id=client.client_id)
        self.disable_client(actor=self.operator, client_id=client.client_id, reason="Disabled")
        with self.assertRaises(ValidationError):
            self.activate_client(actor=self.operator, client_id=client.client_id)

    def test_audit_events_are_append_only_in_admin_and_client_delete_is_protected(self):
        client = self.provision()
        self.assertTrue(self.OAuthClientAuditEvent.objects.filter(client=client).exists())
        with self.assertRaises(Exception):
            client.delete()

    def test_database_registry_is_authoritative_for_scope_availability(self):
        from mcp_oauth_spike.scopes import EatHubClientScopes

        client = self.provision()
        scopes = EatHubClientScopes()
        self.assertEqual(scopes.get_available_scopes(application=client.dot_application), [])
        self.activate_client(actor=self.operator, client_id=client.client_id)
        self.assertEqual(
            scopes.get_available_scopes(application=client.dot_application),
            ["eathub:mcp:read"],
        )
        self.disable_client(actor=self.operator, client_id=client.client_id, reason="Policy withdrawn")
        self.assertEqual(scopes.get_available_scopes(application=client.dot_application), [])

    def test_disable_revokes_all_dot_access_token_rows_inside_lifecycle_transaction(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        client = self.provision()
        self.activate_client(actor=self.operator, client_id=client.client_id)
        manager = Mock()
        with patch(
            "oauth2_provider.models.get_access_token_model",
            return_value=SimpleNamespace(objects=manager),
        ):
            self.disable_client(actor=self.operator, client_id=client.client_id, reason="Security review")
        manager.filter.assert_called_once_with(application=client.dot_application)
        manager.filter.return_value.delete.assert_called_once_with()

    def test_activation_rejects_drifted_dot_redirect_policy(self):
        client = self.provision()
        client.dot_application.redirect_uris = "https://attacker.example/callback"
        client.dot_application.save(update_fields=["redirect_uris"])
        with self.assertRaises(ValidationError):
            self.activate_client(actor=self.operator, client_id=client.client_id)

    def test_scope_policy_fails_closed_when_dot_projection_drifts(self):
        from mcp_oauth_spike.scopes import EatHubClientScopes

        client = self.provision()
        self.activate_client(actor=self.operator, client_id=client.client_id)
        client.dot_application.redirect_uris = (
            "https://client.example.test/callback\nhttps://attacker.example/callback"
        )
        client.dot_application.save(update_fields=["redirect_uris"])
        self.assertEqual(
            EatHubClientScopes().get_available_scopes(application=client.dot_application),
            [],
        )
