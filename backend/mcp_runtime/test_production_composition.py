from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import TestCase

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.schema_validation import JsonSchema202012Validator
from mcp_runtime.config import McpRuntimeConfig
from mcp_runtime.production_composition import build_production_mcp_asgi_app
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement
from products.capabilities.menu_search import build_guest_menu_capability_registry
from mcp_runtime.guest_issuance import GUEST_MENU_SCOPE


MEMBER_ISSUER = "https://auth.eathub.example/o"
GUEST_ISSUER = "https://guest.eathub.example/o"
AUDIENCE = "https://mcp.eathub.example"


class _Validator:
    def __init__(self, issuer):
        self.config = SimpleNamespace(issuer=issuer, audience=AUDIENCE)


class _Checker:
    def is_active(self, **kwargs):
        return True


class _SessionLookup:
    def resolve(self, **kwargs):
        return None


class _FakeMcpApp:
    class Router:
        @asynccontextmanager
        async def lifespan_context(self, _app):
            yield

    router = Router()


class _FakeServer:
    def __init__(self):
        self.path = None
        self.app = _FakeMcpApp()

    def streamable_http_app(self, *, streamable_http_path):
        self.path = streamable_http_path
        return self.app


class ProductionMcpAsgiCompositionTests(TestCase):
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
            MEMBER_ISSUER: _Validator(MEMBER_ISSUER),
            GUEST_ISSUER: _Validator(GUEST_ISSUER),
        }
        self.registry = build_guest_menu_capability_registry()
        self.dispatcher = self._dispatcher()
        self.server = _FakeServer()

    def _dispatcher(self, *, missing_port=None):
        ports = {
            "_audit_sink": object(),
            "_rate_limiter": object(),
            "_idempotency_store": object(),
            "_atomic_unit_of_work": object(),
            "_guest_invocation_guard": object(),
        }
        if missing_port:
            ports[missing_port] = None
        return CapabilityDispatcher(
            registry=self.registry,
            validator=JsonSchema202012Validator(),
            policy=CapabilityPolicy(),
            audit_sink=ports["_audit_sink"],
            rate_limiter=ports["_rate_limiter"],
            idempotency_store=ports["_idempotency_store"],
            atomic_unit_of_work=ports["_atomic_unit_of_work"],
            guest_invocation_guard=ports["_guest_invocation_guard"],
        )

    def _build(self, **overrides):
        args = {
            "runtime_config": self.config,
            "validators_by_issuer": self.validators,
            "guest_issuers": frozenset({GUEST_ISSUER}),
            "principal_resolver": SimpleNamespace(_expected_issuer=MEMBER_ISSUER, _expected_audience=AUDIENCE, resolve=lambda **kwargs: None),
            "registry": self.registry,
            "dispatcher": self.dispatcher,
            "schema_validator": JsonSchema202012Validator(),
            "oauth_scope_policy": OAuthScopePolicy((
                OAuthScopeRequirement(
                    capability_id="menu.search_items",
                    required_scopes=frozenset({GUEST_MENU_SCOPE}),
                ),
            )),
            "publication_allowlist": {
                "menu.search_items": ("menu.search_items", "1.0.0"),
            },
            "dot_activity_checker": _Checker(),
            "session_lookup": _SessionLookup(),
            "server_factory": lambda _adapter: self.server,
        }
        args.update(overrides)
        return build_production_mcp_asgi_app(**args)

    def test_builds_sdk_app_from_canonical_dispatcher_adapter_and_exact_path(self):
        app = self._build()
        self.assertIs(app, self.server.app)
        self.assertEqual(self.server.path, "/mcp/v1")

    def test_disabled_runtime_is_rejected_before_sdk_construction(self):
        disabled = McpRuntimeConfig(
            enabled=False,
            path="/mcp/v1",
            issuer="",
            audience="",
            allowed_client_ids=frozenset(),
            disclosure_purpose="",
            rate_limit_redis_url="",
        )
        with self.assertRaisesRegex(ValueError, "explicitly enabled"):
            self._build(runtime_config=disabled)

    def test_dispatcher_missing_durable_port_is_rejected(self):
        dispatcher = self._dispatcher(missing_port="_audit_sink")
        with self.assertRaisesRegex(ValueError, "missing required durable ports"):
            self._build(dispatcher=dispatcher)

    def test_dispatcher_must_share_exact_registry(self):
        other_registry = build_guest_menu_capability_registry()
        dispatcher = self._dispatcher()
        dispatcher._registry = other_registry
        with self.assertRaisesRegex(ValueError, "exact capability registry"):
            self._build(dispatcher=dispatcher)

    def test_member_principal_resolver_must_pin_the_configured_issuer_and_audience(self):
        resolver = SimpleNamespace(_expected_issuer=GUEST_ISSUER, _expected_audience=AUDIENCE, resolve=lambda **kwargs: None)
        with self.assertRaisesRegex(TypeError, "pinned to the configured issuer"):
            self._build(principal_resolver=resolver)

    def test_unclassified_issuer_is_rejected(self):
        validators = {
            **self.validators,
            "https://untrusted.example/o": _Validator("https://untrusted.example/o"),
        }
        with self.assertRaisesRegex(ValueError, "classified exactly once"):
            self._build(validators_by_issuer=validators)

    def test_missing_live_guest_session_lookup_is_rejected(self):
        with self.assertRaisesRegex(TypeError, "session_lookup"):
            args = {
                "runtime_config": self.config,
                "validators_by_issuer": self.validators,
                "guest_issuers": frozenset({GUEST_ISSUER}),
                "principal_resolver": SimpleNamespace(resolve=lambda **kwargs: None),
                "registry": self.registry,
                "dispatcher": self.dispatcher,
                "schema_validator": JsonSchema202012Validator(),
                "oauth_scope_policy": OAuthScopePolicy(()),
                "publication_allowlist": {"menu.search_items": ("menu.search_items", "1.0.0")},
                "dot_activity_checker": _Checker(),
            }
            build_production_mcp_asgi_app(**args)
