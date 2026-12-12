from types import SimpleNamespace
from unittest import TestCase

from mcp_runtime.config import McpRuntimeConfig
from mcp_sdk_spike.production_composition import (
    build_configured_mcp_capability_adapter,
    build_configured_trusted_mcp_context_factory,
)


MEMBER_ISSUER = "https://auth.eathub.example/o"
GUEST_ISSUER = "https://guest.eathub.example/o"
AUDIENCE = "https://mcp.eathub.example"


class FakeValidator:
    def __init__(self, issuer, audience=AUDIENCE):
        self.config = SimpleNamespace(issuer=issuer, audience=audience)

    def validate_access_token(self, **kwargs):
        raise AssertionError("Validation is not invoked during composition.")


class FakeDotChecker:
    def is_active(self, **kwargs):
        return True


class ProductionCompositionTests(TestCase):
    def setUp(self):
        self.config = McpRuntimeConfig(
            enabled=True,
            path="/mcp/v1",
            issuer=MEMBER_ISSUER,
            audience=AUDIENCE,
            allowed_client_ids=frozenset({"registered-client"}),
            disclosure_purpose="customer_menu_browsing",
            rate_limit_redis_url="rediss://redis.example.test:6379/0",
        )
        self.validators = {
            MEMBER_ISSUER: FakeValidator(MEMBER_ISSUER),
            GUEST_ISSUER: FakeValidator(GUEST_ISSUER),
        }
        self.principal_resolver = object()

    def _build(self, **overrides):
        args = {
            "runtime_config": self.config,
            "validators_by_issuer": self.validators,
            "guest_issuers": frozenset({GUEST_ISSUER}),
            "principal_resolver": self.principal_resolver,
            "dot_activity_checker": FakeDotChecker(),
        }
        args.update(overrides)
        return build_configured_trusted_mcp_context_factory(**args)

    def test_composes_explicit_member_guest_and_client_allow_lists(self):
        factory = self._build()
        authenticator = factory._authenticator
        self.assertEqual(authenticator._trusted_issuers, frozenset(self.validators))
        self.assertEqual(authenticator._allowed_client_ids, frozenset({"registered-client"}))
        self.assertEqual(authenticator._expected_audience, AUDIENCE)

    def test_disabled_runtime_cannot_be_composed(self):
        disabled = McpRuntimeConfig(
            enabled=False, path="/mcp/v1", issuer="", audience="",
            allowed_client_ids=frozenset(), disclosure_purpose="", rate_limit_redis_url="",
        )
        with self.assertRaises(ValueError):
            self._build(runtime_config=disabled)

    def test_unclassified_issuer_is_rejected(self):
        validators = {**self.validators, "https://rogue.example/o": FakeValidator("https://rogue.example/o")}
        with self.assertRaises(ValueError):
            self._build(validators_by_issuer=validators)

    def test_member_issuer_cannot_also_be_guest(self):
        with self.assertRaises(ValueError):
            self._build(guest_issuers=frozenset({MEMBER_ISSUER, GUEST_ISSUER}))

    def test_validator_with_mismatched_audience_is_rejected(self):
        validators = {
            MEMBER_ISSUER: FakeValidator(MEMBER_ISSUER, "https://wrong.example"),
            GUEST_ISSUER: FakeValidator(GUEST_ISSUER),
        }
        with self.assertRaises(ValueError):
            self._build(validators_by_issuer=validators)

    def test_missing_member_validator_is_rejected(self):
        with self.assertRaises(ValueError):
            self._build(validators_by_issuer={GUEST_ISSUER: self.validators[GUEST_ISSUER]})


    def test_adapter_rejects_registry_mismatch_with_dispatcher(self):
        with self.assertRaisesRegex(ValueError, "exact capability registry"):
            build_configured_mcp_capability_adapter(
                runtime_config=self.config,
                validators_by_issuer=self.validators,
                guest_issuers=frozenset({GUEST_ISSUER}),
                principal_resolver=self.principal_resolver,
                registry=object(),
                dispatcher=SimpleNamespace(_registry=object()),
                schema_validator=object(),
                oauth_scope_policy=object(),
                publication_allowlist={},
                dot_activity_checker=FakeDotChecker(),
            )
