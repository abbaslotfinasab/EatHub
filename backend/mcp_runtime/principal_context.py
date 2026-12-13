"""Isolated contract spike for trusted MCP principal -> EatHub tenant context.

This module does not validate bearer tokens. A future OAuth adapter must validate
signature, issuer, audience/resource, time claims, token type and scopes before it
constructs VerifiedExternalPrincipal. Never construct it from MCP tool arguments.
"""
from dataclasses import dataclass
from typing import Protocol

from accounts.application.tenant_context import (
    BusinessAccessDeniedError,
    BusinessContextRequiredError,
    TenantContextResolver,
)
from capabilities.types import ActorContext, ActorType, ExecutionContext, TenantContext


@dataclass(frozen=True)
class VerifiedExternalPrincipal:
    """Claims emitted only by a successful, server-side token validator."""

    issuer: str
    subject: str
    audience: str
    client_id: str
    oauth_scopes: frozenset[str]


class ExternalIdentityUserResolver(Protocol):
    def resolve_active_user_id(self, *, issuer: str, subject: str) -> int | None:
        """Resolve an exact provider namespace + opaque subject to an EatHub User."""
        ...


class ActiveUserReader(Protocol):
    def is_active(self, *, user_id: int) -> bool:
        ...


@dataclass(frozen=True)
class ResolvedMcpContext:
    execution: ExecutionContext
    client_id: str
    oauth_scopes: frozenset[str]


class McpPrincipalContextResolver:
    """Resolve a verified external subject and a separately authorized tenant."""

    def __init__(
        self,
        *,
        expected_issuer: str,
        expected_audience: str,
        identity_users: ExternalIdentityUserResolver,
        users: ActiveUserReader,
        tenants: TenantContextResolver,
    ) -> None:
        if not expected_issuer or not expected_audience:
            raise ValueError("Trusted issuer and audience are required.")
        self._expected_issuer = expected_issuer
        self._expected_audience = expected_audience
        self._identity_users = identity_users
        self._users = users
        self._tenants = tenants

    def resolve(
        self,
        *,
        principal: VerifiedExternalPrincipal,
        business_selector: str,
        request_id: str,
        correlation_id: str,
        disclosure_purpose: str,
    ) -> ResolvedMcpContext:
        if (
            principal.issuer != self._expected_issuer
            or principal.audience != self._expected_audience
            or not principal.subject
            or not principal.client_id
        ):
            raise PermissionError("The MCP principal is not trusted.")

        if not business_selector:
            raise PermissionError("The MCP principal is not authorized.")

        user_id = self._identity_users.resolve_active_user_id(
            issuer=principal.issuer,
            subject=principal.subject,
        )
        if user_id is None or not self._users.is_active(user_id=user_id):
            raise PermissionError("The MCP principal is not authorized.")

        if not request_id or not correlation_id or not disclosure_purpose:
            raise PermissionError("The MCP principal is not authorized.")

        # business_selector is only a selector. The live Membership + Business
        # lookup is the authorization decision; client/model-supplied permissions
        # and tenant IDs are never accepted.
        try:
            tenant = self._tenants.resolve(
                user_id=user_id,
                business_id=business_selector,
            )
        except (BusinessAccessDeniedError, BusinessContextRequiredError) as exc:
            raise PermissionError("The MCP principal is not authorized.") from exc

        execution = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.RESTAURANT_MEMBER,
                actor_id=str(user_id),
                permissions=frozenset(tenant.permissions),
            ),
            tenant=TenantContext(business_id=str(tenant.business_id)),
            channel="mcp",
            disclosure_purpose=disclosure_purpose,
            request_id=request_id,
            correlation_id=correlation_id,
        )
        return ResolvedMcpContext(
            execution=execution,
            client_id=principal.client_id,
            oauth_scopes=principal.oauth_scopes,
        )
