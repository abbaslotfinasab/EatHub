"""Explicit Django-backed MCP adapter composition with guest lifecycle protection.

This factory wires the dispatch guard and durable Django adapters. It does not
select an OAuth vendor, create guest tokens, mount an ASGI route, or enable
production traffic. Callers must provide a reviewed token validator, member
principal resolver, configured rate limiter and explicit publication allow-list.
"""
from __future__ import annotations

from collections.abc import Mapping

from capabilities.django_adapters import DjangoAuditSink, DjangoIdempotencyStore
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.registry import CapabilityRegistry
from capabilities.redis_rate_limiter import build_redis_rate_limiter
from capabilities.schema_validation import JsonSchema202012Validator
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from mcp_sdk_spike.composition import build_trusted_mcp_context_factory
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.token_validation_contract import (
    OAuthAccessTokenValidator,
    OAuthScopePolicy,
)
from table_context.infrastructure.guest_invocation_guard_runtime import (
    build_guest_table_session_invocation_guard,
)


def build_django_mcp_capability_adapter(
    *,
    registry: CapabilityRegistry,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    disclosure_purpose: str,
    oauth_scope_policy: OAuthScopePolicy,
    publication_allowlist: Mapping[str, tuple[str, str]],
    rate_limiter=None,
) -> McpCapabilityAdapter:
    """Compose the Django-backed adapter; never silently omit guest dispatch guard."""
    context_factory = build_trusted_mcp_context_factory(
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose=disclosure_purpose,
    )
    dispatcher = CapabilityDispatcher(
        registry=registry,
        validator=JsonSchema202012Validator(),
        policy=CapabilityPolicy(),
        audit_sink=DjangoAuditSink(),
        rate_limiter=rate_limiter or build_redis_rate_limiter(),
        idempotency_store=DjangoIdempotencyStore(),
        guest_invocation_guard=build_guest_table_session_invocation_guard(),
    )
    return McpCapabilityAdapter(
        registry=registry,
        dispatcher=dispatcher,
        context_factory=context_factory,
        schema_validator=JsonSchema202012Validator(),
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=publication_allowlist,
    )
