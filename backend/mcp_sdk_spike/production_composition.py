"""Explicit production-shaped MCP trust composition; no HTTP routes are mounted.

This is a dependency-injected composition root only. The host application must
still decide whether and where to mount a transport after separate review.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp_runtime.composition import build_access_token_validator
from mcp_runtime.config import McpRuntimeConfig
from mcp_runtime.dot_activity import DotAccessTokenActivityChecker
from mcp_sdk_spike.guest_session_context import ActiveTableSessionLookup, GuestTableSessionContextResolver
from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.table_session_lookup import DjangoTableSessionLookup
from mcp_sdk_spike.trusted_context_factory import McpOAuthTrustedContextFactory


def build_configured_trusted_mcp_context_factory(
    *,
    runtime_config: McpRuntimeConfig,
    validators_by_issuer: Mapping[str, Any],
    guest_issuers: frozenset[str],
    principal_resolver: McpPrincipalContextResolver,
    dot_activity_checker: Any | None = None,
    session_lookup: ActiveTableSessionLookup | None = None,
) -> McpOAuthTrustedContextFactory:
    """Compose the complete token-to-principal trust boundary from trusted inputs.

    The enabled runtime config supplies the one member issuer, resource audience,
    registered client allow-list, and disclosure purpose. Every issuer validator
    must expose a matching immutable config profile (issuer + audience). Guest
    issuers are explicit and cannot be inferred from token contents.

    This function does not construct an HTTP app, register URLs, read secrets,
    fetch remote metadata, or enable the runtime. Callers must explicitly pass
    an enabled config and prebuilt validators with pinned JWKS URLs.
    """
    if not isinstance(runtime_config, McpRuntimeConfig) or runtime_config.enabled is not True:
        raise ValueError("An explicitly enabled MCP runtime configuration is required.")
    if not isinstance(validators_by_issuer, Mapping) or not validators_by_issuer:
        raise ValueError("A non-empty fixed issuer-validator mapping is required.")
    if not isinstance(guest_issuers, frozenset):
        raise ValueError("Guest issuers must be supplied as an explicit frozenset.")

    validators = dict(validators_by_issuer)
    if runtime_config.issuer not in validators:
        raise ValueError("The configured member issuer has no trusted validator.")
    if runtime_config.issuer in guest_issuers:
        raise ValueError("The member issuer cannot also be a guest issuer.")
    if frozenset(validators) != frozenset({runtime_config.issuer}) | guest_issuers:
        raise ValueError("Every trusted issuer must be classified exactly once as member or guest.")

    # Refuse validators whose pinned crypto profile disagrees with host config.
    for issuer, validator in validators.items():
        profile = getattr(validator, "config", None)
        if (
            profile is None
            or getattr(profile, "issuer", None) != issuer
            or getattr(profile, "audience", None) != runtime_config.audience
        ):
            raise ValueError("Every issuer validator must pin its exact issuer and configured resource audience.")

    checker = dot_activity_checker or DotAccessTokenActivityChecker()
    token_validator = build_access_token_validator(
        validators_by_issuer=validators,
        member_issuer=runtime_config.issuer,
        guest_issuers=guest_issuers,
        dot_activity_checker=checker,
    )
    authenticator = OAuthMcpContextAuthenticator(
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        trusted_issuers=frozenset(validators),
        expected_audience=runtime_config.audience,
        allowed_client_ids=runtime_config.allowed_client_ids,
        guest_context_resolver=GuestTableSessionContextResolver(
            session_lookup=session_lookup or DjangoTableSessionLookup(),
        ),
    )
    return McpOAuthTrustedContextFactory(
        authenticator=authenticator,
        disclosure_purpose=runtime_config.disclosure_purpose,
    )
