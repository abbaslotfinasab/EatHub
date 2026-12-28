"""Isolated MCP composition for tenant-scoped employee discovery."""
from __future__ import annotations

from accounts.capabilities.business_employees import (
    DISCLOSURE_PURPOSE,
    VERSION,
    build_business_employees_capability_registry,
)
from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement

BUSINESS_EMPLOYEES_PUBLICATION_ALLOWLIST = {
    "employees.list": ("employees.list", VERSION),
}


def build_business_employees_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy((OAuthScopeRequirement(
        capability_id="employees.list",
        required_scopes=frozenset({"eathub:mcp:read"}),
    ),))


def build_business_employees_mcp_capability_adapter(
    *, token_validator, principal_resolver, expected_issuer: str,
    expected_audience: str, allowed_client_ids: frozenset[str], rate_limiter,
):
    if rate_limiter is None:
        raise ValueError("An explicit business_employees_read rate limiter is required.")
    return build_django_mcp_capability_adapter(
        registry=build_business_employees_capability_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose=DISCLOSURE_PURPOSE,
        oauth_scope_policy=build_business_employees_oauth_scope_policy(),
        publication_allowlist=BUSINESS_EMPLOYEES_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
    )
