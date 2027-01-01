from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase

from mcp_runtime.config import McpRuntimeConfig
from capabilities.types import ActorType, TenantMode
from mcp_sdk_spike.trust_domain_registry import CapabilityTrustDomain, CapabilityTrustDomainRegistry
from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
from mcp_sdk_spike.token_validation_contract import TokenPrincipalKind, ValidatedAccessToken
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
            guest_issuers=frozenset({GUEST_ISSUER}),
            allowed_client_ids_by_issuer={
                MEMBER_ISSUER: frozenset({"member-client"}),
                GUEST_ISSUER: frozenset({"guest-client"}),
            },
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
        self.assertEqual(authenticator._allowed_client_ids_by_issuer, {
            MEMBER_ISSUER: frozenset({"member-client"}),
            GUEST_ISSUER: frozenset({"guest-client"}),
        })
        self.assertEqual(authenticator._expected_audience, AUDIENCE)

    def test_multi_issuer_factory_accepts_capability_scoped_trust_registry(self):
        trust_domains = CapabilityTrustDomainRegistry((
            CapabilityTrustDomain(
                capability_id="menu.search_items",
                version="1.0.0",
                disclosure_purpose="customer_menu_browsing",
                allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER}),
                tenant_mode=TenantMode.TABLE_SESSION,
            ),
        ))
        factory = self._build(trust_domain_registry=trust_domains)
        self.assertIs(factory._trust_domains, trust_domains)
        self.assertIsNone(factory._disclosure_purpose)

    def test_multi_issuer_factory_keeps_fixed_and_capability_scoped_purposes_exclusive(self):
        trust_domains = CapabilityTrustDomainRegistry((
            CapabilityTrustDomain(
                capability_id="menu.search_items",
                version="1.0.0",
                disclosure_purpose="customer_menu_browsing",
                allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER}),
                tenant_mode=TenantMode.TABLE_SESSION,
            ),
        ))
        factory = self._build(trust_domain_registry=trust_domains)
        with self.assertRaises(PermissionError):
            factory.resolve(SimpleNamespace())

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

    def test_runtime_guest_allow_list_must_match_composition_exactly(self):
        with self.assertRaisesRegex(ValueError, "runtime-configured guest issuer"):
            self._build(guest_issuers=frozenset())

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

    def test_client_registered_for_member_issuer_is_rejected_on_guest_issuer(self):
        token = ValidatedAccessToken(
            issuer=GUEST_ISSUER,
            subject="guest-session",
            audience=AUDIENCE,
            client_id="member-client",
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            scopes=frozenset(),
            issued_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            table_session_id="321",
            token_id="cross-issuer-client",
        )

        class TokenValidator:
            def validate_access_token(self, **kwargs):
                return token

        authenticator = OAuthMcpContextAuthenticator(
            token_validator=TokenValidator(),
            principal_resolver=object(),
            trusted_issuers=frozenset({MEMBER_ISSUER, GUEST_ISSUER}),
            expected_audience=AUDIENCE,
            allowed_client_ids_by_issuer={
                MEMBER_ISSUER: frozenset({"member-client"}),
                GUEST_ISSUER: frozenset({"guest-client"}),
            },
            guest_context_resolver=object(),
        )
        with self.assertRaises(PermissionError):
            authenticator.authenticate(
                bearer_token="opaque-test-token",
                business_selector=None,
                request_id="request-1",
                correlation_id="correlation-1",
                disclosure_purpose="customer_menu_browsing",
            )

    def test_multi_issuer_authenticator_rejects_shared_legacy_allow_list(self):
        with self.assertRaisesRegex(ValueError, "issuer-specific"):
            OAuthMcpContextAuthenticator(
                token_validator=object(),
                principal_resolver=object(),
                trusted_issuers=frozenset({MEMBER_ISSUER, GUEST_ISSUER}),
                expected_audience=AUDIENCE,
                allowed_client_ids=frozenset({"shared-client"}),
            )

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
