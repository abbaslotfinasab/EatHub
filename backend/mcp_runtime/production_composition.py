"""Dependency-injected production MCP composition; never activates the ASGI route.

The host must call this factory only after the runtime feature gate is explicitly
enabled and every trusted dependency has been provisioned. This module owns no
OAuth client provisioning, key loading, route registration, or deployment flag.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.registry import CapabilityRegistry
from capabilities.schema_validation import SchemaValidator
from capabilities.types import Availability
from mcp_runtime.config import McpRuntimeConfig
from mcp_runtime.capability_adapter import McpCapabilityAdapter
from mcp_runtime.sdk_app import build_mcp_sdk_asgi_app
from mcp_runtime.principal_context import McpPrincipalContextResolver
from mcp_runtime.token_contract import OAuthScopePolicy
from mcp_runtime.guest_session_context import ActiveTableSessionLookup
from mcp_runtime.trust_domain_registry import CapabilityTrustDomainRegistry


_REQUIRED_DISPATCHER_PORTS = (
    "_audit_sink",
    "_rate_limiter",
    "_idempotency_store",
    "_atomic_unit_of_work",
    "_guest_invocation_guard",
)


def _validate_dispatcher(dispatcher: CapabilityDispatcher, registry: CapabilityRegistry) -> None:
    if not isinstance(dispatcher, CapabilityDispatcher):
        raise TypeError("A canonical CapabilityDispatcher is required.")
    if dispatcher._registry is not registry:
        raise ValueError("The MCP adapter and Dispatcher must share the exact capability registry.")
    missing = [name for name in _REQUIRED_DISPATCHER_PORTS if getattr(dispatcher, name, None) is None]
    if missing:
        raise ValueError("The production Dispatcher is missing required durable ports.")


def build_production_mcp_asgi_app(
    *,
    runtime_config: McpRuntimeConfig,
    validators_by_issuer: Mapping[str, Any],
    guest_issuers: frozenset[str],
    principal_resolver: McpPrincipalContextResolver,
    registry: CapabilityRegistry,
    dispatcher: CapabilityDispatcher,
    schema_validator: SchemaValidator,
    oauth_scope_policy: OAuthScopePolicy,
    publication_allowlist: Mapping[str, tuple[str, str]],
    dot_activity_checker: Any,
    session_lookup: ActiveTableSessionLookup,
    trust_domain_registry: CapabilityTrustDomainRegistry | None = None,
    confirmation_coordinator: Any | None = None,
    server_factory: Callable[[Any], Any] | None = None,
) -> Any:
    """Build the authenticated SDK ASGI app from explicit, trusted dependencies.

    This factory intentionally has no environment-driven defaults. In
    particular, online member-token revocation and live guest TableSession
    resolution must be supplied explicitly; an unavailable dependency cannot
    silently degrade into a permissive implementation.
    """
    if not isinstance(runtime_config, McpRuntimeConfig) or runtime_config.enabled is not True:
        raise ValueError("An explicitly enabled MCP runtime configuration is required.")
    if not isinstance(validators_by_issuer, Mapping) or not validators_by_issuer:
        raise ValueError("A non-empty fixed issuer-validator mapping is required.")
    if not isinstance(guest_issuers, frozenset):
        raise ValueError("Guest issuers must be supplied as an explicit frozenset.")
    if runtime_config.issuer not in validators_by_issuer or runtime_config.issuer in guest_issuers:
        raise ValueError("The configured member issuer must be classified exactly once.")
    if frozenset(validators_by_issuer) != frozenset({runtime_config.issuer}) | guest_issuers:
        raise ValueError("Every trusted issuer must be classified exactly once as member or guest.")
    if (
        principal_resolver is None
        or not callable(getattr(principal_resolver, "resolve", None))
        or getattr(principal_resolver, "_expected_issuer", None) != runtime_config.issuer
        or getattr(principal_resolver, "_expected_audience", None) != runtime_config.audience
    ):
        raise TypeError("A member principal resolver pinned to the configured issuer and audience is required.")
    if dot_activity_checker is None or not callable(getattr(dot_activity_checker, "is_active", None)):
        raise TypeError("An explicit online member-token activity checker is required.")
    if session_lookup is None or not callable(getattr(session_lookup, "resolve", None)):
        raise TypeError("An explicit live TableSession lookup is required.")
    if not isinstance(registry, CapabilityRegistry):
        raise TypeError("A canonical CapabilityRegistry is required.")
    if schema_validator is None or not callable(getattr(schema_validator, "validate", None)):
        raise TypeError("A canonical capability SchemaValidator is required.")
    if not isinstance(oauth_scope_policy, OAuthScopePolicy):
        raise TypeError("An explicit OAuth scope policy is required.")
    if not isinstance(publication_allowlist, Mapping) or not publication_allowlist:
        raise ValueError("An explicit non-empty capability publication allow-list is required.")

    for issuer, validator in validators_by_issuer.items():
        profile = getattr(validator, "config", None)
        if (
            profile is None
            or getattr(profile, "issuer", None) != issuer
            or getattr(profile, "audience", None) != runtime_config.audience
        ):
            raise ValueError("Every issuer validator must pin its exact issuer and configured resource audience.")

    for tool_name, capability_ref in publication_allowlist.items():
        if (
            not isinstance(tool_name, str)
            or not tool_name
            or not isinstance(capability_ref, tuple)
            or len(capability_ref) != 2
        ):
            raise ValueError("Every publication entry must map a canonical tool name to an exact capability ID and version.")
        capability_id, version = capability_ref
        if tool_name != capability_id:
            raise ValueError("MCP tool names must preserve the canonical capability ID.")
        definition = registry.resolve(capability_id, version)
        if definition.availability == Availability.CONFIRMATION_ONLY:
            if (
                confirmation_coordinator is None
                or definition.effect.value != "write"
                or definition.preflight_handler is None
            ):
                raise ValueError("Confirmation-only capabilities require an explicit durable confirmation coordinator and preflight.")
        elif definition.availability != Availability.IMPLEMENTED:
            raise ValueError("Only implemented or explicitly confirmation-gated capabilities may be published.")
        if trust_domain_registry is None:
            if runtime_config.disclosure_purpose not in definition.allowed_disclosure_purposes:
                raise ValueError("Every published capability must explicitly allow the configured disclosure purpose.")
        else:
            trust_domain_registry.validate_definition(definition)

    if trust_domain_registry is not None:
        expected_trust_keys = frozenset(publication_allowlist.values())
        if trust_domain_registry.keys() != expected_trust_keys:
            raise ValueError("Trust-domain descriptors must exactly match the published capability contracts.")

    _validate_dispatcher(dispatcher, registry)
    # Keep the optional MCP SDK import behind the explicit enabled factory call.
    from mcp_runtime.trusted_context_factory import McpOAuthTrustedContextFactory
    from mcp_runtime.oauth_context_authenticator import OAuthMcpContextAuthenticator
    from mcp_runtime.guest_session_context import GuestTableSessionContextResolver
    from mcp_runtime.table_session_lookup import DjangoTableSessionLookup
    from mcp_runtime.composition import build_access_token_validator
    from mcp_runtime.dot_activity import DotAccessTokenActivityChecker

    checker = dot_activity_checker
    token_validator = build_access_token_validator(
        validators_by_issuer=dict(validators_by_issuer),
        member_issuer=runtime_config.issuer,
        guest_issuers=guest_issuers,
        dot_activity_checker=checker,
    )
    authenticator = OAuthMcpContextAuthenticator(
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        trusted_issuers=frozenset(validators_by_issuer),
        expected_audience=runtime_config.audience,
        allowed_client_ids_by_issuer=runtime_config.allowed_client_ids_by_issuer,
        guest_context_resolver=GuestTableSessionContextResolver(
            session_lookup=session_lookup,
        ),
    )
    context_factory = McpOAuthTrustedContextFactory(
        authenticator=authenticator,
        trust_domains=trust_domain_registry,
    ) if trust_domain_registry is not None else McpOAuthTrustedContextFactory(
        authenticator=authenticator,
        disclosure_purpose=runtime_config.disclosure_purpose,
    )
    adapter = McpCapabilityAdapter(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        registry=registry,
        dispatcher=dispatcher,
        schema_validator=schema_validator,
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=publication_allowlist,
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        trust_domain_registry=trust_domain_registry,
        confirmation_coordinator=confirmation_coordinator,
    )
    return build_mcp_sdk_asgi_app(
        capability_adapter=adapter,
        path=runtime_config.path,
        server_factory=server_factory,
    )
