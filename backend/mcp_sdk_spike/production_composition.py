"""Explicit production-shaped MCP trust and adapter composition.

Dependency-injected only: this module does not construct an HTTP app, register
URLs, fetch metadata, load secrets, or mount a public MCP endpoint.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.registry import CapabilityRegistry
from capabilities.schema_validation import SchemaValidator
from mcp_runtime.composition import build_access_token_validator
from mcp_runtime.config import McpRuntimeConfig
from mcp_runtime.dot_activity import DotAccessTokenActivityChecker
from mcp_runtime.token_contract import (
    AccessTokenValidationError as RuntimeAccessTokenValidationError,
    ValidatedAccessToken as RuntimeValidatedAccessToken,
)
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from mcp_sdk_spike.guest_session_context import ActiveTableSessionLookup, GuestTableSessionContextResolver
from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.table_session_lookup import DjangoTableSessionLookup
from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError as SdkAccessTokenValidationError,
    OAuthScopePolicy,
    TokenPrincipalKind as SdkTokenPrincipalKind,
    ValidatedAccessToken as SdkValidatedAccessToken,
)
from mcp_sdk_spike.trusted_context_factory import McpOAuthTrustedContextFactory
from mcp_sdk_spike.trust_domain_registry import CapabilityTrustDomainRegistry


class _McpSdkTokenValidatorAdapter:
    """Bridge the runtime trust-chain DTO to the MCP adapter's validated DTO.

    Only a successfully validated projection is copied; raw JWT claims and
    caller-provided data never cross this adapter.
    """

    def __init__(self, delegate: Any) -> None:
        self._delegate = delegate

    def validate_access_token(
        self, *, bearer_token: str, expected_issuer: str | None,
        expected_audience: str,
    ) -> SdkValidatedAccessToken:
        try:
            token = self._delegate.validate_access_token(
                bearer_token=bearer_token,
                expected_issuer=expected_issuer,
                expected_audience=expected_audience,
            )
        except RuntimeAccessTokenValidationError as exc:
            raise SdkAccessTokenValidationError(
                "The MCP access token is not trusted."
            ) from exc
        if not isinstance(token, RuntimeValidatedAccessToken):
            raise SdkAccessTokenValidationError(
                "The MCP access token is not trusted."
            )
        try:
            return SdkValidatedAccessToken(
                issuer=token.issuer,
                subject=token.subject,
                audience=token.audience,
                client_id=token.client_id,
                principal_kind=SdkTokenPrincipalKind(token.principal_kind.value),
                scopes=token.scopes,
                issued_at=token.issued_at,
                expires_at=token.expires_at,
                table_session_id=token.table_session_id,
                token_id=token.token_id,
            )
        except (AttributeError, TypeError, ValueError) as exc:
            raise SdkAccessTokenValidationError(
                "The MCP access token is not trusted."
            ) from exc


def build_configured_trusted_mcp_context_factory(
    *,
    runtime_config: McpRuntimeConfig,
    validators_by_issuer: Mapping[str, Any],
    guest_issuers: frozenset[str],
    principal_resolver: McpPrincipalContextResolver,
    dot_activity_checker: Any | None = None,
    session_lookup: ActiveTableSessionLookup | None = None,
    trust_domain_registry: CapabilityTrustDomainRegistry | None = None,
) -> McpOAuthTrustedContextFactory:
    """Compose the complete token-to-principal trust boundary from trusted inputs."""
    if not isinstance(runtime_config, McpRuntimeConfig) or runtime_config.enabled is not True:
        raise ValueError("An explicitly enabled MCP runtime configuration is required.")
    if not isinstance(validators_by_issuer, Mapping) or not validators_by_issuer:
        raise ValueError("A non-empty fixed issuer-validator mapping is required.")
    if not isinstance(guest_issuers, frozenset):
        raise ValueError("Guest issuers must be supplied as an explicit frozenset.")
    if guest_issuers != runtime_config.guest_issuers:
        raise ValueError("Guest issuer validators must exactly match the runtime-configured guest issuer allow-list.")

    validators = dict(validators_by_issuer)
    if runtime_config.issuer not in validators:
        raise ValueError("The configured member issuer has no trusted validator.")
    if runtime_config.issuer in guest_issuers:
        raise ValueError("The member issuer cannot also be a guest issuer.")
    if frozenset(validators) != frozenset({runtime_config.issuer}) | guest_issuers:
        raise ValueError("Every trusted issuer must be classified exactly once as member or guest.")

    for issuer, validator in validators.items():
        profile = getattr(validator, "config", None)
        if (
            profile is None
            or getattr(profile, "issuer", None) != issuer
            or getattr(profile, "audience", None) != runtime_config.audience
        ):
            raise ValueError("Every issuer validator must pin its exact issuer and configured resource audience.")

    checker = dot_activity_checker or DotAccessTokenActivityChecker()
    runtime_token_validator = build_access_token_validator(
        validators_by_issuer=validators,
        member_issuer=runtime_config.issuer,
        guest_issuers=guest_issuers,
        dot_activity_checker=checker,
    )
    token_validator = _McpSdkTokenValidatorAdapter(runtime_token_validator)
    authenticator = OAuthMcpContextAuthenticator(
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        trusted_issuers=frozenset(validators),
        expected_audience=runtime_config.audience,
        allowed_client_ids_by_issuer=runtime_config.allowed_client_ids_by_issuer,
        guest_context_resolver=GuestTableSessionContextResolver(
            session_lookup=session_lookup or DjangoTableSessionLookup(),
        ),
    )
    if trust_domain_registry is not None:
        return McpOAuthTrustedContextFactory(
            authenticator=authenticator,
            trust_domains=trust_domain_registry,
        )
    return McpOAuthTrustedContextFactory(
        authenticator=authenticator,
        disclosure_purpose=runtime_config.disclosure_purpose,
    )


def build_configured_mcp_capability_adapter(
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
    session_lookup: ActiveTableSessionLookup | None = None,
    trust_domain_registry: CapabilityTrustDomainRegistry | None = None,
    confirmation_coordinator=None,
) -> McpCapabilityAdapter:
    """Compose the trusted auth boundary with the canonical MCP Dispatcher adapter.

    Dispatcher, registry, rate limiter, audit sink and guest invocation guard
    are explicit dependencies. This function never silently supplies permissive
    infrastructure or activates an HTTP transport.
    """
    if getattr(dispatcher, "_registry", None) is not registry:
        raise ValueError("The MCP adapter and Dispatcher must share the exact capability registry.")

    context_factory = build_configured_trusted_mcp_context_factory(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        trust_domain_registry=trust_domain_registry,
    )
    return McpCapabilityAdapter(
        registry=registry,
        dispatcher=dispatcher,
        context_factory=context_factory,
        schema_validator=schema_validator,
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=publication_allowlist,
        confirmation_coordinator=confirmation_coordinator,
    )
