"""Production-shaped OAuth/MCP composition for confirmed employee management mutations.

This factory does not mount routes, enable flags, promote dependencies,
apply migrations or deploy traffic.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable

from capabilities.schema_validation import SchemaValidator
from mcp_runtime.config import McpRuntimeConfig
from mcp_runtime.principal_context import McpPrincipalContextResolver
from mcp_runtime.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement

EMPLOYEE_ROLE_UPDATE_PUBLICATION_ALLOWLIST = {
    "employees.update_role": ("employees.update_role", "1.0.0"),
}
EMPLOYEE_DEACTIVATION_PUBLICATION_ALLOWLIST = {
    "employees.deactivate": ("employees.deactivate", "1.0.0"),
}


def build_employee_role_update_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy((
        OAuthScopeRequirement(
            capability_id="employees.update_role",
            required_scopes=frozenset({"employees:role:update"}),
        ),
    ))


def build_employee_deactivation_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy((
        OAuthScopeRequirement(
            capability_id="employees.deactivate",
            required_scopes=frozenset({"employees:deactivate"}),
        ),
    ))


def build_employee_role_update_production_mcp_sdk_asgi_app(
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
    """Build the explicitly confirmed role mutation adapter; never mounts routes."""
    if confirmation_coordinator is None:
        raise ValueError("An explicit EatHub confirmation coordinator is required.")
    if (
        not isinstance(runtime_config, McpRuntimeConfig)
        or runtime_config.enabled is not True
        or runtime_config.disclosure_purpose != "business_staff_management"
    ):
        raise ValueError(
            "An enabled runtime config with business_staff_management purpose is required."
        )

    from django.conf import settings

    if getattr(settings, "CAPABILITY_RATE_LIMIT_REDIS_URL", None) != runtime_config.rate_limit_redis_url:
        raise ValueError("The Django Redis rate-limit URL must exactly match the validated MCP runtime configuration.")
    policies = getattr(settings, "CAPABILITY_RATE_LIMIT_POLICIES", None)
    if not isinstance(policies, Mapping) or "business_employee_role_mutation" not in policies:
        raise ValueError("An explicit business_employee_role_mutation rate-limit policy is required.")

    from accounts.capabilities.employee_role_update import build_employee_role_update_capability_registry
    from capabilities.django_composition import build_django_capability_dispatcher
    from mcp_runtime.production_composition import build_production_mcp_sdk_asgi_app

    registry = build_employee_role_update_capability_registry()
    dispatcher = build_django_capability_dispatcher(
        registry=registry,
        validator=schema_validator,
    )
    if dispatcher.registry is not registry:
        raise ValueError("The production Dispatcher must use the exact employee role update registry.")

    return build_production_mcp_sdk_asgi_app(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        registry=registry,
        dispatcher=dispatcher,
        schema_validator=schema_validator,
        oauth_scope_policy=build_employee_role_update_oauth_scope_policy(),
        publication_allowlist=EMPLOYEE_ROLE_UPDATE_PUBLICATION_ALLOWLIST,
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        server_factory=server_factory,
        confirmation_coordinator=confirmation_coordinator,
    )
