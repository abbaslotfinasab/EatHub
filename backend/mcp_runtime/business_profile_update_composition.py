"""Production-shaped OAuth/MCP composition for confirmed business profile updates.

This factory composes a capability but does not mount routes, enable flags,
promote OAuth dependencies, apply migrations or deploy traffic.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable

from capabilities.registry import CapabilityRegistry
from capabilities.schema_validation import SchemaValidator
from mcp_runtime.config import McpRuntimeConfig
from mcp_runtime.principal_context import McpPrincipalContextResolver
from mcp_runtime.token_validation_contract import (
    OAuthScopePolicy,
    OAuthScopeRequirement,
)

BUSINESS_PROFILE_UPDATE_PUBLICATION_ALLOWLIST = {
    "businesses.update_profile": ("businesses.update_profile", "1.0.0"),
}


def build_business_profile_update_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy((
        OAuthScopeRequirement(
            capability_id="businesses.update_profile",
            required_scopes=frozenset({"business:profile:update"}),
        ),
    ))


def build_business_profile_update_production_mcp_sdk_asgi_app(
    *,
    runtime_config: McpRuntimeConfig,
    validators_by_issuer: Mapping[str, Any],
    guest_issuers: frozenset[str],
    principal_resolver: McpPrincipalContextResolver,
    schema_validator: SchemaValidator,
    confirmation_coordinator: Any,
    dot_activity_checker: Any | None = None,
    session_lookup: Any | None = None,
    server_factory: Callable[[Any], Any] | None = None,
):
    """Build the owner-only confirmed profile-write adapter from trusted inputs."""
    if confirmation_coordinator is None:
        raise ValueError("An explicit EatHub confirmation coordinator is required.")
    if (
        not isinstance(runtime_config, McpRuntimeConfig)
        or runtime_config.enabled is not True
        or runtime_config.disclosure_purpose != "business_profile_management"
    ):
        raise ValueError(
            "An enabled runtime config with business_profile_management purpose is required."
        )

    from django.conf import settings

    if getattr(settings, "CAPABILITY_RATE_LIMIT_REDIS_URL", None) != runtime_config.rate_limit_redis_url:
        raise ValueError("The Django Redis rate-limit URL must exactly match the validated MCP runtime configuration.")
    policies = getattr(settings, "CAPABILITY_RATE_LIMIT_POLICIES", None)
    if not isinstance(policies, Mapping) or "business_profile_mutation" not in policies:
        raise ValueError("An explicit business_profile_mutation rate-limit policy is required.")

    from accounts.capabilities.business_profile_update import (
        build_business_profile_update_capability_registry,
    )
    from capabilities.django_composition import build_django_capability_dispatcher
    from mcp_runtime.production_composition import build_production_mcp_sdk_asgi_app

    registry = build_business_profile_update_capability_registry()
    dispatcher = build_django_capability_dispatcher(
        registry=registry,
        validator=schema_validator,
    )
    if dispatcher.registry is not registry:
        raise ValueError("The production Dispatcher must use the exact business profile update registry.")

    return build_production_mcp_sdk_asgi_app(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        registry=registry,
        dispatcher=dispatcher,
        schema_validator=schema_validator,
        oauth_scope_policy=build_business_profile_update_oauth_scope_policy(),
        publication_allowlist=BUSINESS_PROFILE_UPDATE_PUBLICATION_ALLOWLIST,
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        server_factory=server_factory,
        confirmation_coordinator=confirmation_coordinator,
    )
