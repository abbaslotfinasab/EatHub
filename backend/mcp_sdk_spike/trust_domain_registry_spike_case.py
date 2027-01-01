"""Contract tests for server-selected per-capability MCP trust domains."""
import unittest
from dataclasses import dataclass
from types import SimpleNamespace

from capabilities.types import ActorContext, ActorType, ExecutionContext, TenantContext, TenantMode
from mcp_sdk_spike.trust_domain_registry import (
    CapabilityTrustDomain,
    CapabilityTrustDomainRegistry,
)
from mcp_sdk_spike.trusted_context_factory import McpOAuthTrustedContextFactory


class Headers(dict):
    def get(self, key, default=None):
        return super().get(key.lower(), default)


@dataclass(frozen=True)
class Authenticated:
    execution: ExecutionContext
    oauth_scopes: frozenset[str] = frozenset()


class Authenticator:
    def __init__(self, by_purpose):
        self.by_purpose = by_purpose
        self.calls = []

    def authenticate(self, **kwargs):
        self.calls.append(kwargs)
        return self.by_purpose[kwargs["disclosure_purpose"]]


def request():
    return SimpleNamespace(
        request=SimpleNamespace(
            headers=Headers({"authorization": "Bearer signed-token"})
        )
    )


def execution(actor_type, purpose, business_id=None, table_session_id=None):
    return ExecutionContext(
        actor=ActorContext(actor_type=actor_type, actor_id="trusted-actor"),
        tenant=TenantContext(
            business_id=business_id,
            table_session_id=table_session_id,
        ),
        channel="mcp",
        disclosure_purpose=purpose,
        request_id="server-request",
        correlation_id="server-correlation",
    )


class CapabilityTrustDomainRegistryTests(unittest.TestCase):
    def setUp(self):
        self.member = CapabilityTrustDomain(
            capability_id="orders.list",
            version="1.0.0",
            disclosure_purpose="restaurant_order_management",
            allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
            tenant_mode=TenantMode.REQUIRED,
        )
        self.guest = CapabilityTrustDomain(
            capability_id="menu.search_items",
            version="1.0.0",
            disclosure_purpose="customer_menu_browsing",
            allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER}),
            tenant_mode=TenantMode.TABLE_SESSION,
        )
        self.registry = CapabilityTrustDomainRegistry((self.member, self.guest))

    def test_exact_capability_version_lookup_and_duplicate_rejection(self):
        self.assertIs(self.registry.resolve("orders.list", "1.0.0"), self.member)
        with self.assertRaises(PermissionError):
            self.registry.resolve("orders.list", "2.0.0")
        with self.assertRaises(ValueError):
            CapabilityTrustDomainRegistry((self.member, self.member))

    def test_descriptor_map_is_read_only(self):
        with self.assertRaises(TypeError):
            self.registry._descriptors[("orders.list", "2.0.0")] = self.member

    def test_context_factory_selects_disclosure_purpose_from_server_descriptor(self):
        member_context = Authenticated(
            execution(ActorType.RESTAURANT_MEMBER, "restaurant_order_management", "business-1")
        )
        guest_context = Authenticated(
            execution(
                ActorType.ANONYMOUS_CUSTOMER,
                "customer_menu_browsing",
                "business-2",
                "session-3",
            )
        )
        authenticator = Authenticator({
            "restaurant_order_management": member_context,
            "customer_menu_browsing": guest_context,
        })
        factory = McpOAuthTrustedContextFactory(
            authenticator=authenticator,
            trust_domains=self.registry,
        )

        self.assertIs(
            factory.resolve_for_capability(
                request(), capability_id="orders.list", version="1.0.0"
            ),
            member_context,
        )
        self.assertIs(
            factory.resolve_for_capability(
                request(), capability_id="menu.search_items", version="1.0.0"
            ),
            guest_context,
        )
        self.assertEqual(
            [call["disclosure_purpose"] for call in authenticator.calls],
            ["restaurant_order_management", "customer_menu_browsing"],
        )

    def test_guest_context_cannot_cross_into_member_capability(self):
        guest_context = Authenticated(
            execution(
                ActorType.ANONYMOUS_CUSTOMER,
                "customer_menu_browsing",
                "business-2",
                "session-3",
            )
        )
        factory = McpOAuthTrustedContextFactory(
            authenticator=Authenticator({
                "restaurant_order_management": guest_context,
            }),
            trust_domains=self.registry,
        )
        with self.assertRaises(PermissionError):
            factory.resolve_for_capability(
                request(), capability_id="orders.list", version="1.0.0"
            )

    def test_member_context_cannot_cross_into_guest_table_session_capability(self):
        member_context = Authenticated(
            execution(ActorType.RESTAURANT_MEMBER, "customer_menu_browsing", "business-1")
        )
        factory = McpOAuthTrustedContextFactory(
            authenticator=Authenticator({"customer_menu_browsing": member_context}),
            trust_domains=self.registry,
        )
        with self.assertRaises(PermissionError):
            factory.resolve_for_capability(
                request(), capability_id="menu.search_items", version="1.0.0"
            )

    def test_wrong_tenant_shape_is_rejected(self):
        no_table_context = Authenticated(
            execution(ActorType.ANONYMOUS_CUSTOMER, "customer_menu_browsing", "business-2")
        )
        factory = McpOAuthTrustedContextFactory(
            authenticator=Authenticator({"customer_menu_browsing": no_table_context}),
            trust_domains=self.registry,
        )
        with self.assertRaises(PermissionError):
            factory.resolve_for_capability(
                request(), capability_id="menu.search_items", version="1.0.0"
            )


if __name__ == "__main__":
    unittest.main()
