"""Build a guest ExecutionContext from a validated OAuth TableSession claim.

This resolver never consumes MCP tool arguments, request headers, MCP metadata,
or durable customer identity. The session lookup adapter must query current
persisted TableContext state for every invocation.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping, Protocol

from capabilities.types import (
    ActorContext,
    ActorType,
    ExecutionContext,
    TenantContext,
)
from mcp_sdk_spike.principal_context import ResolvedMcpContext
from mcp_sdk_spike.token_validation_contract import (
    TokenPrincipalKind,
    ValidatedAccessToken,
)


class ActiveTableSessionLookup(Protocol):
    def resolve(self, *, table_session_id: str) -> Mapping[str, object] | None:
        """Return server-derived active session fields or None when unavailable."""
        ...


@dataclass(frozen=True, slots=True)
class GuestTableSessionContextResolver:
    """Resolve anonymous guest context without consulting ExternalIdentity."""

    session_lookup: ActiveTableSessionLookup

    def resolve(
        self,
        *,
        token: ValidatedAccessToken,
        request_id: str,
        correlation_id: str,
        disclosure_purpose: str,
    ) -> ResolvedMcpContext:
        if (
            token.principal_kind != TokenPrincipalKind.ANONYMOUS_CUSTOMER
            or not token.table_session_id
        ):
            raise PermissionError("The MCP guest context is not authorized.")
        if not request_id or not correlation_id or not disclosure_purpose:
            raise PermissionError("The MCP guest context is not authorized.")

        session = self.session_lookup.resolve(
            table_session_id=token.table_session_id,
        )
        if not isinstance(session, Mapping):
            raise PermissionError("The MCP guest context is not authorized.")

        business_id = session.get("business_id")
        table_id = session.get("table_id")
        table_session_id = session.get("table_session_id")
        expires_at = session.get("expires_at")
        if (
            isinstance(business_id, bool)
            or not isinstance(business_id, int)
            or business_id <= 0
            or isinstance(table_id, bool)
            or not isinstance(table_id, int)
            or table_id <= 0
            or isinstance(table_session_id, bool)
            or not isinstance(table_session_id, int)
            or table_session_id <= 0
            or str(table_session_id) != token.table_session_id
            or not isinstance(expires_at, datetime)
            or expires_at.tzinfo is None
            or expires_at.utcoffset() is None
            or expires_at <= datetime.now(timezone.utc)
        ):
            raise PermissionError("The MCP guest context is not authorized.")

        execution = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.ANONYMOUS_CUSTOMER,
                actor_id=f"table-session:{table_session_id}",
                permissions=frozenset(),
            ),
            tenant=TenantContext(
                business_id=str(business_id),
                table_session_id=str(table_session_id),
            ),
            channel="mcp",
            disclosure_purpose=disclosure_purpose,
            request_id=request_id,
            correlation_id=correlation_id,
        )
        return ResolvedMcpContext(
            execution=execution,
            client_id=token.client_id,
            oauth_scopes=token.scopes,
        )
