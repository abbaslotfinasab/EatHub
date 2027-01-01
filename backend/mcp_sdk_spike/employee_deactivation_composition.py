"""Isolated MCP SDK composition for confirmed employee membership deactivation."""
from __future__ import annotations

from accounts.capabilities.employee_deactivation import (
    DISCLOSURE_PURPOSE, RATE_LIMIT_CLASS, VERSION,
    build_employee_deactivation_capability_registry,
)
from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement

EMPLOYEE_DEACTIVATION_PUBLICATION_ALLOWLIST = {
    "employees.deactivate": ("employees.deactivate", VERSION),
}


def build_employee_deactivation_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy((OAuthScopeRequirement(
        capability_id="employees.deactivate",
        required_scopes=frozenset({"employees:deactivate"}),
    ),))


def build_employee_deactivation_mcp_capability_adapter(
    *, token_validator, principal_resolver, expected_issuer: str,
    expected_audience: str, allowed_client_ids: frozenset[str],
    confirmation_coordinator, rate_limiter,
):
    if confirmation_coordinator is None:
        raise ValueError("An explicit EatHub confirmation coordinator is required.")
    if rate_limiter is None:
        raise ValueError(f"An explicit {RATE_LIMIT_CLASS} rate limiter is required.")
    return build_django_mcp_capability_adapter(
        registry=build_employee_deactivation_capability_registry(),
        token_validator=token_validator, principal_resolver=principal_resolver,
        expected_issuer=expected_issuer, expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids, disclosure_purpose=DISCLOSURE_PURPOSE,
        oauth_scope_policy=build_employee_deactivation_oauth_scope_policy(),
        publication_allowlist=EMPLOYEE_DEACTIVATION_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter, confirmation_coordinator=confirmation_coordinator,
    )
