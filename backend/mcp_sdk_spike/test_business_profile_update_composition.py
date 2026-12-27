from unittest import TestCase
from accounts.capabilities.business_profile_update import VERSION
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import CapabilityError
from mcp_sdk_spike.business_profile_update_composition import (
    BUSINESS_PROFILE_UPDATE_PUBLICATION_ALLOWLIST,
    build_business_profile_update_mcp_capability_adapter,
    build_business_profile_update_oauth_scope_policy,
)
from mcp_sdk_spike.capability_adapter import _PENDING_CONFIRMATION_OUTPUT_SCHEMA
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError


class BusinessProfileUpdateMcpCompositionTests(TestCase):
    def test_publication_allowlist_is_exact_and_versioned(self):
        self.assertEqual(BUSINESS_PROFILE_UPDATE_PUBLICATION_ALLOWLIST,
                         {"businesses.update_profile": ("businesses.update_profile", VERSION)})

    def test_profile_update_requires_its_granular_oauth_scope(self):
        policy = build_business_profile_update_oauth_scope_policy()
        policy.authorize(capability_id="businesses.update_profile",
                         granted_scopes=frozenset({"business:profile:update"}))
        for scope in ("eathub:mcp:read", "business:create", "eathub:mcp:write"):
            with self.subTest(scope=scope), self.assertRaises(OAuthScopeDeniedError):
                policy.authorize(capability_id="businesses.update_profile",
                                 granted_scopes=frozenset({scope}))

    def test_pending_confirmation_schema_accepts_profile_change_summary(self):
        JsonSchema202012Validator().validate({
            "status": "confirmation_required", "capability": "businesses.update_profile",
            "version": VERSION,
            "operation": {"title": "Update business profile", "changes": {"name": "New name"}},
            "confirmation_url": "https://eathub.example/confirm/opaque-locator",
            "expires_at": "2026-12-28T12:00:00Z",
        }, _PENDING_CONFIRMATION_OUTPUT_SCHEMA)

    def test_pending_confirmation_schema_preserves_order_contract_and_rejects_mixed_shapes(self):
        validator = JsonSchema202012Validator()
        base = {
            "status": "confirmation_required",
            "capability": "orders.update_status",
            "version": "1.0.0",
            "confirmation_url": "https://eathub.example/confirm/opaque-locator",
            "expires_at": "2026-12-28T12:00:00Z",
        }
        validator.validate({
            **base,
            "operation": {"title": "Update order status", "order_id": 17, "target_status": "ready"},
        }, _PENDING_CONFIRMATION_OUTPUT_SCHEMA)
        validator.validate({
            **base,
            "capability": "businesses.update_profile",
            "operation": {"title": "Update business profile", "changes": {"name": "New name"}},
        }, _PENDING_CONFIRMATION_OUTPUT_SCHEMA)
        for operation in (
            {"title": "Incomplete order"},
            {"title": "Empty profile", "changes": {}},
            {"title": "Mixed summary", "order_id": 17, "target_status": "ready", "changes": {"name": "X"}},
        ):
            with self.subTest(operation=operation), self.assertRaises(CapabilityError):
                validator.validate({**base, "operation": operation}, _PENDING_CONFIRMATION_OUTPUT_SCHEMA)

    def test_factory_requires_explicit_confirmation_and_rate_limit_dependencies(self):
        common = dict(token_validator=object(), principal_resolver=object(),
            expected_issuer="https://auth.eathub.example/o",
            expected_audience="https://mcp.eathub.example",
            allowed_client_ids=frozenset({"client-1"}), rate_limiter=object())
        with self.assertRaises(ValueError):
            build_business_profile_update_mcp_capability_adapter(**common, confirmation_coordinator=None)
