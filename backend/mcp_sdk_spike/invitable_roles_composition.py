"""Isolated MCP composition for owner-authorized invite-role discovery."""
from __future__ import annotations

from accounts.capabilities.invitable_roles import DISCLOSURE_PURPOSE, VERSION, build_invitable_roles_capability_registry
from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement

INVITABLE_ROLES_PUBLICATION_ALLOWLIST = {
    "businesses.list_invitable_roles": ("businesses.list_invitable_roles", VERSION),
}


def build_invitable_roles_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy((OAuthScopeRequirement(
        capability_id="businesses.list_invitable_roles",
        required_scopes=frozenset({"eathub:mcp:read"}),
    ),))


def build_invitable_roles_mcp_capability_adapter(
    *, token_validator, principal_resolver, expected_issuer: str,
    expected_audience: str, allowed_client_ids: frozenset[str], rate_limiter,
):
    if rate_limiter is None:
        raise ValueError("An explicit business_invite_roles_read rate limiter is required.")
    return build_django_mcp_capability_adapter(
        registry=build_invitable_roles_capability_registry(), token_validator=token_validator,
        principal_resolver=principal_resolver, expected_issuer=expected_issuer,
        expected_audience=expected_audience, allowed_client_ids=allowed_client_ids,
        disclosure_purpose=DISCLOSURE_PURPOSE,
        oauth_scope_policy=build_invitable_roles_oauth_scope_policy(),
        publication_allowlist=INVITABLE_ROLES_PUBLICATION_ALLOWLIST, rate_limiter=rate_limiter,
    )
