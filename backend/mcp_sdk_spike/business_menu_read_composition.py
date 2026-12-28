"""OAuth/MCP composition for tenant-scoped business menu reads."""
from __future__ import annotations

from accounts.capabilities.business_menu_read import (
    DISCLOSURE_PURPOSE, VERSION, build_business_menu_read_capability_registry,
)
from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement

BUSINESS_MENU_READ_PUBLICATION_ALLOWLIST = {
    "menus.list": ("menus.list", VERSION),
    "menus.get": ("menus.get", VERSION),
}


def build_business_menu_read_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy(tuple(
        OAuthScopeRequirement(capability_id=capability_id, required_scopes=frozenset({"eathub:mcp:read"}))
        for capability_id in ("menus.list", "menus.get")
    ))


def build_business_menu_read_mcp_capability_adapter(
    *, token_validator, principal_resolver, expected_issuer: str,
    expected_audience: str, allowed_client_ids: frozenset[str], rate_limiter,
):
    if rate_limiter is None:
        raise ValueError("An explicit business_menu_read rate limiter is required.")
    return build_django_mcp_capability_adapter(
        registry=build_business_menu_read_capability_registry(),
        token_validator=token_validator, principal_resolver=principal_resolver,
        expected_issuer=expected_issuer, expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids, disclosure_purpose=DISCLOSURE_PURPOSE,
        oauth_scope_policy=build_business_menu_read_oauth_scope_policy(),
        publication_allowlist=BUSINESS_MENU_READ_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
    )
