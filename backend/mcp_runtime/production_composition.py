"""Production MCP SDK composition root (transport remains opt-in).

This is the single assembly point for the trusted MCP adapter and official
Streamable HTTP SDK app. It accepts only already-constructed, trusted
infrastructure: issuer validators, the Member principal resolver, canonical
capability registry/dispatcher, and the explicit OAuth scope policy.

No routes are mounted here, no credentials are loaded, and no feature flag is
changed. The caller must pass the returned ASGI app to
mcp_runtime.asgi.build_feature_gated_asgi from an explicitly reviewed
deployment composition. The current trust-chain implementation is still
provided by the isolated SDK integration package; this root makes that
dependency visible rather than silently constructing it.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.registry import CapabilityRegistry
from capabilities.schema_validation import SchemaValidator
from mcp_runtime.config import McpRuntimeConfig
from mcp_runtime.sdk_app import build_mcp_sdk_asgi_app
from mcp_sdk_spike.production_composition import build_configured_mcp_capability_adapter
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy


def build_production_mcp_sdk_asgi_app(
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
    dot_activity_checker: Any | None = None,
    session_lookup: Any | None = None,
    server_factory: Callable[[Any], Any] | None = None,
) -> Any:
    """Build the authenticated SDK ASGI app from explicit production inputs.

    This function is intentionally not called by EatHub.asgi yet. It refuses
    disabled or incomplete configuration and never provides fallback auth,
    rate-limiting, audit, idempotency, or TableSession infrastructure.
    """
    if not isinstance(runtime_config, McpRuntimeConfig) or runtime_config.enabled is not True:
        raise ValueError("An explicitly enabled MCP runtime configuration is required.")
    if not isinstance(registry, CapabilityRegistry):
        raise TypeError("The canonical CapabilityRegistry is required.")
    if not isinstance(dispatcher, CapabilityDispatcher):
        raise TypeError("The canonical CapabilityDispatcher is required.")
    if getattr(dispatcher, "_registry", None) is not registry:
        raise ValueError("The MCP adapter and Dispatcher must share the exact registry.")
    if not callable(getattr(schema_validator, "validate", None)):
        raise TypeError("The canonical schema validator is required.")
    if not isinstance(oauth_scope_policy, OAuthScopePolicy):
        raise TypeError("An explicit OAuth scope policy is required.")
    if not isinstance(publication_allowlist, Mapping) or not publication_allowlist:
        raise ValueError("An explicit non-empty MCP publication allow-list is required.")

    adapter = build_configured_mcp_capability_adapter(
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
    )
    return build_mcp_sdk_asgi_app(
        capability_adapter=adapter,
        path=runtime_config.path,
        server_factory=server_factory,
    )
