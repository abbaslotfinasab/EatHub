"""End-to-end local MCP tool execution through trusted OAuth context and Dispatcher.

No network transport, URL registration, or public endpoint is created here.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

import jwt
from mcp.types import CallToolRequestParams

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.ports import InvocationAuditEvent
from capabilities.schema_validation import JsonSchema202012Validator
from mcp_runtime.config import McpRuntimeConfig
from mcp_sdk_spike.production_composition import build_configured_mcp_capability_adapter
from mcp_runtime.token_contract import TokenPrincipalKind, ValidatedAccessToken
from mcp_sdk_spike.token_validation_contract import (
    OAuthScopePolicy,
    OAuthScopeRequirement,
)
from products.capabilities.menu_search import build_guest_menu_capability_registry


MEMBER_ISSUER = "https://auth.eathub.example/o"
GUEST_ISSUER = "https://guest.eathub.example/o"
AUDIENCE = "https://mcp.eathub.example"
CLIENT_ID = "registered-client"


class FakeValidator:
    def __init__(self, issuer):
        self.config = SimpleNamespace(issuer=issuer, audience=AUDIENCE)

    def validate_access_token(self, *, bearer_token, expected_issuer, expected_audience):
        assert expected_issuer in (None, self.config.issuer)
        assert expected_audience == AUDIENCE
        return ValidatedAccessToken(
            issuer=self.config.issuer,
            subject="guest-session-subject",
            audience=AUDIENCE,
            client_id=CLIENT_ID,
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            scopes=frozenset({"eathub:menu:search"}),
            issued_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            table_session_id="321",
            token_id="guest-token-1",
        )


class FakeDotChecker:
    def is_active(self, **kwargs):
        return True


class FakeSessionLookup:
    def __init__(self):
        self.requested_ids = []

    def resolve(self, *, table_session_id):
        self.requested_ids.append(table_session_id)
        return {
            "business_id": 42,
            "table_id": 7,
            "table_session_id": 321,
            "expires_at": datetime.now(timezone.utc) + timedelta(minutes=20),
        }


class FakeMenuRepository:
    def __init__(self):
        self.calls = []

    def search_table_session_menu_items(self, **kwargs):
        self.calls.append(kwargs)
        return [SimpleNamespace(
            id=9,
            menu_id=3,
            menu_name="Lunch",
            category="Pizza",
            name="Margherita",
            description="Tomato and mozzarella",
            price=Decimal("12.50"),
            image_url=None,
        )]


class FakeRateLimiter:
    def check(self, *, rate_limit_class, context):
        assert rate_limit_class == "guest_menu_search"
        assert context.tenant.business_id == "42"


class FakeAuditSink:
    def __init__(self):
        self.events = []

    def record(self, event: InvocationAuditEvent):
        self.events.append(event)


class FakeGuestInvocationGuard:
    def __init__(self):
        self.calls = 0

    def execute(self, *, context, operation):
        self.calls += 1
        assert context.tenant.table_session_id == "321"
        return operation()


class ProductionMcpToolExecutionTests(TestCase):
    def test_guest_menu_tool_executes_through_trusted_context_and_dispatcher(self):
        async def run():
            config = McpRuntimeConfig(
                enabled=True,
                path="/mcp/v1",
                issuer=MEMBER_ISSUER,
                audience=AUDIENCE,
                allowed_client_ids=frozenset({CLIENT_ID}),
                disclosure_purpose="customer_menu_browsing",
                rate_limit_redis_url="rediss://redis.example.test:6379/0",
                guest_issuers=frozenset({GUEST_ISSUER}),
                allowed_client_ids_by_issuer={
                    MEMBER_ISSUER: frozenset({"member-client"}),
                    GUEST_ISSUER: frozenset({CLIENT_ID}),
                },
            )
            session_lookup = FakeSessionLookup()
            repository = FakeMenuRepository()
            registry = build_guest_menu_capability_registry(repository=repository)
            audit = FakeAuditSink()
            guard = FakeGuestInvocationGuard()
            dispatcher = CapabilityDispatcher(
                registry=registry,
                validator=JsonSchema202012Validator(),
                policy=CapabilityPolicy(),
                audit_sink=audit,
                rate_limiter=FakeRateLimiter(),
                guest_invocation_guard=guard,
            )
            adapter = build_configured_mcp_capability_adapter(
                runtime_config=config,
                validators_by_issuer={
                    MEMBER_ISSUER: FakeValidator(MEMBER_ISSUER),
                    GUEST_ISSUER: FakeValidator(GUEST_ISSUER),
                },
                guest_issuers=frozenset({GUEST_ISSUER}),
                principal_resolver=object(),
                registry=registry,
                dispatcher=dispatcher,
                schema_validator=JsonSchema202012Validator(),
                oauth_scope_policy=OAuthScopePolicy((
                    OAuthScopeRequirement(
                        capability_id="menu.search_items",
                        required_scopes=frozenset({"eathub:menu:search"}),
                    ),
                )),
                publication_allowlist={
                    "menu.search_items": ("menu.search_items", "1.0.0"),
                },
                dot_activity_checker=FakeDotChecker(),
                session_lookup=session_lookup,
            )

            bearer = jwt.encode({"iss": GUEST_ISSUER}, "local-test-key-material-at-least-32-bytes-long", algorithm="HS256")
            request_context = SimpleNamespace(request=SimpleNamespace(headers={
                "authorization": f"Bearer {bearer}",
                "x-business-id": "999999",
            }))
            result = await adapter.call_tool(
                request_context,
                CallToolRequestParams(name="menu.search_items", arguments={"query": "pizza"}),
            )

            assert result.is_error is False, result.structured_content
            assert result.structured_content == {
                "items": [{
                    "id": 9,
                    "menu_id": 3,
                    "menu_name": "Lunch",
                    "category": "Pizza",
                    "name": "Margherita",
                    "description": "Tomato and mozzarella",
                    "price": "12.50",
                    "image_url": None,
                }],
                "has_more": False,
                "next_offset": None,
            }
            assert session_lookup.requested_ids == ["321"]
            assert repository.calls == [{
                "business_id": 42,
                "query": "pizza",
                "category": "",
                "offset": 0,
                "limit": 10,
            }]
            assert guard.calls == 1
            assert len(audit.events) == 1
            assert audit.events[0].outcome == "success"
            assert audit.events[0].actor_type == "anonymous_customer"
            assert audit.events[0].business_id == "42"

        asyncio.run(run())
