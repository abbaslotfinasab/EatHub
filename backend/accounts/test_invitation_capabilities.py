from datetime import datetime, timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from accounts.capabilities.invitations import (
    DISCLOSURE_PURPOSE,
    INVITATION_PUBLICATION_ALLOWLIST,
    LIST_VERSION,
    VERSION,
    build_invitation_capability_registry,
)
from capabilities.types import ActorContext, ActorType, TenantContext, ExecutionContext, TenantMode, Effect, IdempotencyMode
from capabilities.schema_validation import JsonSchema202012Validator
from mcp_sdk_spike.django_adapter_composition import build_invitation_oauth_scope_policy
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError


class FakeInvitationLifecycle:
    def __init__(self):
        self.calls = []
        self.list_has_more = False

    def list_my_pending_page(self, *, user_id, page=1, page_size=50):
        self.calls.append(("list", user_id, page, page_size))
        return ((SimpleNamespace(
            pk=7, business_id=3, business=SimpleNamespace(name="Cafe"),
            role_id=4, role=SimpleNamespace(name="Cashier"),
            expires_at=datetime(2027, 1, 1, tzinfo=timezone.utc),
        ),), self.list_has_more)

    def accept(self, *, user_id, invitation_id):
        self.calls.append(("accept", user_id, invitation_id))
        return 81

    def decline(self, *, user_id, invitation_id):
        self.calls.append(("decline", user_id, invitation_id))

    def create(self, *, actor_id, business_id, email, role_id):
        self.calls.append(("create", actor_id, business_id, email, role_id))
        return SimpleNamespace(
            pk=9, status="PENDING",
            expires_at=datetime(2027, 1, 1, tzinfo=timezone.utc),
        )

    def revoke(self, *, actor_id, business_id, invitation_id, reason=""):
        self.calls.append(("revoke", actor_id, business_id, invitation_id, reason))


def _context(*, actor_id="41", business_id=None, permissions=frozenset()):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=actor_id,
            permissions=permissions,
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1",
        correlation_id="correlation-1",
    )


class InvitationCapabilityTests(SimpleTestCase):
    def setUp(self):
        self.lifecycle = FakeInvitationLifecycle()
        self.registry = build_invitation_capability_registry(lifecycle=self.lifecycle)
        self.definitions = {item.capability_id: item for item in self.registry.definitions()}

    def test_exact_five_capabilities_are_registered_and_publishable(self):
        expected = {
            "invitations.create",
            "invitations.list_mine",
            "invitations.accept",
            "invitations.decline",
            "invitations.revoke",
        }
        self.assertEqual(set(self.definitions), expected)
        self.assertEqual(set(INVITATION_PUBLICATION_ALLOWLIST), expected)
        self.assertEqual(self.definitions["invitations.list_mine"].version, LIST_VERSION)
        self.assertTrue(all(
            item.version == VERSION
            for key, item in self.definitions.items()
            if key != "invitations.list_mine"
        ))
        self.assertTrue(all(item.availability.value == "implemented" for item in self.definitions.values()))

    def test_recipient_inbox_and_transitions_are_account_scoped(self):
        for capability_id in ("invitations.list_mine", "invitations.accept", "invitations.decline"):
            definition = self.definitions[capability_id]
            self.assertEqual(definition.tenant_mode, TenantMode.PUBLIC)
            self.assertEqual(definition.allowed_actor_types, frozenset({ActorType.RESTAURANT_MEMBER}))

        listed = self.definitions["invitations.list_mine"].handler({}, _context())
        self.assertEqual(listed["invitations"][0]["invitation_id"], 7)
        self.assertEqual(listed["invitations"][0]["business_name"], "Cafe")

        accepted = self.definitions["invitations.accept"].handler(
            {"invitation_id": 7}, _context()
        )
        self.assertEqual(accepted, {"accepted": True, "membership_id": 81})

        declined = self.definitions["invitations.decline"].handler(
            {"invitation_id": 8}, _context()
        )
        self.assertEqual(declined, {"declined": True, "invitation_id": 8})
        self.assertEqual(self.lifecycle.calls[:3], [
            ("list", 41, 1, 50), ("accept", 41, 7), ("decline", 41, 8)
        ])

    def test_owner_mutations_require_tenant_and_employees_create(self):
        for capability_id in ("invitations.create", "invitations.revoke"):
            definition = self.definitions[capability_id]
            self.assertEqual(definition.tenant_mode, TenantMode.REQUIRED)
            self.assertEqual(definition.effect, Effect.WRITE)
            self.assertEqual(definition.required_scopes, frozenset({"employees.create"}))
            self.assertEqual(definition.idempotency, IdempotencyMode.REQUIRED)

        create_definition = self.definitions["invitations.create"]
        self.assertIn("invite_role_id", create_definition.input_schema["properties"])
        self.assertNotIn("role_id", create_definition.input_schema["properties"])
        created = create_definition.handler(
            {"email": "staff@example.test", "invite_role_id": 4},
            _context(business_id="3", permissions=frozenset({"employees.create"})),
        )
        self.assertEqual(created["invitation_id"], 9)
        self.assertEqual(
            self.lifecycle.calls[-1],
            ("create", 41, 3, "staff@example.test", 4),
        )

        revoked = self.definitions["invitations.revoke"].handler(
            {"invitation_id": 9, "reason": "No longer needed"},
            _context(business_id="3", permissions=frozenset({"employees.create"})),
        )
        self.assertEqual(revoked, {"revoked": True, "invitation_id": 9})
        self.assertEqual(
            self.lifecycle.calls[-1],
            ("revoke", 41, 3, 9, "No longer needed"),
        )

    def test_account_inbox_never_uses_client_supplied_user_or_business_ids(self):
        definition = self.definitions["invitations.list_mine"]
        self.assertEqual(
            set(definition.input_schema["properties"]), {"page", "page_size"}
        )
        self.assertEqual(definition.input_schema["additionalProperties"], False)
        result = definition.handler({}, _context(actor_id="52"))
        self.assertEqual(result["invitations"][0]["invitation_id"], 7)
        self.assertEqual(self.lifecycle.calls[-1], ("list", 52, 1, 50))

    def test_list_output_matches_declared_schema(self):
        definition = self.definitions["invitations.list_mine"]
        output = definition.handler({}, _context())
        JsonSchema202012Validator().validate(output, definition.output_schema)
        item_schema = definition.output_schema["properties"]["invitations"]["items"]
        self.assertIn("role_id", item_schema["properties"])
        self.assertNotIn("invite_role_id", item_schema["properties"])

    def test_invitation_inbox_paginates_and_reports_more_results(self):
        definition = self.definitions["invitations.list_mine"]
        self.lifecycle.list_has_more = True
        output = definition.handler({"page": 3, "page_size": 25}, _context())
        self.assertEqual(output["page"], 3)
        self.assertEqual(output["page_size"], 25)
        self.assertTrue(output["has_more"])
        self.assertEqual(self.lifecycle.calls[-1], ("list", 41, 3, 25))
        JsonSchema202012Validator().validate(output, definition.output_schema)
        self.assertEqual(definition.input_schema["properties"]["page_size"]["maximum"], 100)
        self.assertEqual(definition.output_schema["properties"]["invitations"]["maxItems"], 100)

    def test_every_invitation_write_requires_transport_idempotency(self):
        for capability_id in (
            "invitations.accept",
            "invitations.decline",
            "invitations.create",
            "invitations.revoke",
        ):
            self.assertEqual(
                self.definitions[capability_id].idempotency,
                IdempotencyMode.REQUIRED,
            )

    def test_canonical_oauth_scope_mapping_is_explicit_and_separate_from_rbac(self):
        policy = build_invitation_oauth_scope_policy()
        policy.authorize(
            capability_id="invitations.list_mine",
            granted_scopes=frozenset({"invitation:read"}),
        )
        for capability_id in (
            "invitations.accept",
            "invitations.decline",
            "invitations.create",
            "invitations.revoke",
        ):
            policy.authorize(
                capability_id=capability_id,
                granted_scopes=frozenset({"invitation:write"}),
            )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="invitations.create",
                granted_scopes=frozenset({"invitation:read"}),
            )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="invitations.list_mine",
                granted_scopes=frozenset({"invitation:write"}),
            )

    def test_disclosure_purpose_is_explicit(self):
        self.assertTrue(all(
            item.allowed_disclosure_purposes == frozenset({DISCLOSURE_PURPOSE})
            for item in self.definitions.values()
        ))
