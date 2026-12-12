from unittest.mock import Mock, patch
import unittest

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.registry import CapabilityRegistry
from mcp_runtime.config import McpRuntimeConfig
from mcp_runtime import production_composition as composition
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy


def _dependencies():
    registry = Mock(spec=CapabilityRegistry)
    dispatcher = Mock(spec=CapabilityDispatcher)
    dispatcher._registry = registry
    principal_resolver = Mock(spec=McpPrincipalContextResolver)
    return registry, dispatcher, principal_resolver


def _config(*, enabled=True):
    return McpRuntimeConfig(enabled=enabled, path="/mcp/v1", issuer="https://auth.example.test", audience="https://api.example.test/mcp", allowed_client_ids=frozenset({"client-1"}), disclosure_purpose="customer_menu_browsing", rate_limit_redis_url="rediss://redis.example.test:6379/0")


class ProductionCompositionTests(unittest.TestCase):
    def test_production_composition_rejects_disabled_runtime(self):
        registry, dispatcher, principal_resolver = _dependencies()
        with self.assertRaisesRegex(ValueError, "explicitly enabled"):
            composition.build_production_mcp_sdk_asgi_app(runtime_config=_config(enabled=False), validators_by_issuer={"https://auth.example.test": object()}, guest_issuers=frozenset(), principal_resolver=principal_resolver, registry=registry, dispatcher=dispatcher, schema_validator=object(), oauth_scope_policy=OAuthScopePolicy(()), publication_allowlist={"menu.search_items@1.0.0": ("menu.search_items", "1.0.0")})

    def test_production_composition_requires_shared_registry(self):
        registry, dispatcher, principal_resolver = _dependencies()
        dispatcher._registry = Mock(spec=CapabilityRegistry)
        with self.assertRaisesRegex(ValueError, "share the exact registry"):
            composition.build_production_mcp_sdk_asgi_app(runtime_config=_config(), validators_by_issuer={"https://auth.example.test": object()}, guest_issuers=frozenset(), principal_resolver=principal_resolver, registry=registry, dispatcher=dispatcher, schema_validator=Mock(validate=Mock()), oauth_scope_policy=OAuthScopePolicy(()), publication_allowlist={"menu.search_items@1.0.0": ("menu.search_items", "1.0.0")})

    def test_production_composition_wires_trust_adapter_and_sdk_transport(self):
        registry, dispatcher, principal_resolver = _dependencies()
        adapter, sdk_app, validator = object(), object(), object()
        build_adapter, build_sdk_app = Mock(return_value=adapter), Mock(return_value=sdk_app)
        schema_validator, scope_policy = Mock(validate=Mock()), OAuthScopePolicy(())
        allowlist, server_factory = {"menu.search_items@1.0.0": ("menu.search_items", "1.0.0")}, Mock()
        with patch.object(composition, "build_configured_mcp_capability_adapter", build_adapter), patch.object(composition, "build_mcp_sdk_asgi_app", build_sdk_app):
            result = composition.build_production_mcp_sdk_asgi_app(runtime_config=_config(), validators_by_issuer={"https://auth.example.test": validator}, guest_issuers=frozenset(), principal_resolver=principal_resolver, registry=registry, dispatcher=dispatcher, schema_validator=schema_validator, oauth_scope_policy=scope_policy, publication_allowlist=allowlist, server_factory=server_factory)
        self.assertIs(result, sdk_app)
        build_adapter.assert_called_once_with(runtime_config=_config(), validators_by_issuer={"https://auth.example.test": validator}, guest_issuers=frozenset(), principal_resolver=principal_resolver, registry=registry, dispatcher=dispatcher, schema_validator=schema_validator, oauth_scope_policy=scope_policy, publication_allowlist=allowlist, dot_activity_checker=None, session_lookup=None)
        build_sdk_app.assert_called_once_with(capability_adapter=adapter, path="/mcp/v1", server_factory=server_factory)