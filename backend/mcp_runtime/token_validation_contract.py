"""OAuth scope policy types retained as a focused runtime module.

Validated token DTOs and the validator protocol are canonically owned by
:m​​od:`mcp_runtime.token_contract`; imports here are compatibility re-exports
for callers that group authorization policy imports together.
"""
from dataclasses import dataclass

from mcp_runtime.token_contract import (
    AccessTokenValidationError,
    OAuthAccessTokenValidator,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


@dataclass(frozen=True, slots=True)
class OAuthScopeRequirement:
    """Explicit OAuth scope requirement for one published MCP capability."""

    capability_id: str
    required_scopes: frozenset[str]

    def __post_init__(self) -> None:
        if not isinstance(self.capability_id, str) or not self.capability_id.strip():
            raise ValueError("Capability ID is required.")
        if not isinstance(self.required_scopes, frozenset) or not self.required_scopes:
            raise ValueError("At least one OAuth scope is required.")
        if any(
            not isinstance(scope, str) or not scope or not scope.strip()
            for scope in self.required_scopes
        ):
            raise ValueError("OAuth scopes must be non-empty strings.")


class OAuthScopeDeniedError(Exception):
    """The validated access token lacks a capability's required OAuth scope."""


class OAuthScopePolicy:
    """Enforce OAuth scopes separately from EatHub RBAC permission codes."""

    def __init__(self, requirements: tuple[OAuthScopeRequirement, ...]) -> None:
        self._requirements = {item.capability_id: item.required_scopes for item in requirements}
        if len(self._requirements) != len(requirements):
            raise ValueError("Duplicate capability scope requirements are not allowed.")

    def authorize(self, *, capability_id: str, granted_scopes: frozenset[str]) -> None:
        required = self._requirements.get(capability_id)
        if required is None:
            raise OAuthScopeDeniedError("No OAuth scope policy is configured.")
        if not required.issubset(granted_scopes):
            raise OAuthScopeDeniedError("The access token lacks a required OAuth scope.")
