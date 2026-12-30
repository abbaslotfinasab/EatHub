"""Trusted MCP transport-to-authenticator context factory for Streamable HTTP.

Only the Authorization bearer is used as a credential, and it is passed
through the configured OAuth validator. X-Business-Id is merely a member
tenant selector; live Membership resolution remains authoritative. No MCP
_meta, transport session ID, protocol request ID or tool argument is authority.
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Protocol


class McpAuthenticator(Protocol):
    def authenticate(
        self,
        *,
        bearer_token: str,
        business_selector: str | None,
        request_id: str,
        correlation_id: str,
        disclosure_purpose: str,
    ):
        ...


class McpOAuthTrustedContextFactory:
    def __init__(
        self,
        *,
        authenticator: McpAuthenticator,
        disclosure_purpose: str,
    ) -> None:
        if not isinstance(disclosure_purpose, str) or not disclosure_purpose.strip():
            raise ValueError("A server-configured disclosure purpose is required.")
        self._authenticator = authenticator
        self._disclosure_purpose = disclosure_purpose

    def resolve(self, request_context):
        return self.resolve_for_purpose(request_context, self._disclosure_purpose)

    def resolve_for_purpose(self, request_context, disclosure_purpose: str):
        if not isinstance(disclosure_purpose, str) or not disclosure_purpose.strip():
            raise PermissionError("The MCP disclosure purpose is not configured.")
        request = getattr(request_context, "request", None)
        headers = getattr(request, "headers", None)
        if headers is None:
            raise PermissionError("The MCP request is not authenticated.")

        authorization = headers.get("authorization")
        if not isinstance(authorization, str):
            raise PermissionError("The MCP request is not authenticated.")
        parts = authorization.strip().split()
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
            raise PermissionError("The MCP request is not authenticated.")

        # This is only a selector for restaurant-member resolution. The
        # authenticator deliberately ignores it for anonymous TableSession
        # principals and always derives their tenant from persisted session state.
        business_selector = headers.get("x-business-id")
        if business_selector is not None and (
            not isinstance(business_selector, str)
            or not business_selector.strip()
            or len(business_selector) > 128
        ):
            raise PermissionError("The MCP request is not authenticated.")

        # A retry key is caller-provided operation metadata, never identity or
        # authority. It is copied only into the trusted execution envelope;
        # capability arguments remain unable to override it.
        idempotency_key = headers.get("idempotency-key")
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str)
            or not 1 <= len(idempotency_key) <= 128
            or not idempotency_key.isascii()
            or any(ord(character) < 33 or ord(character) > 126 for character in idempotency_key)
        ):
            raise PermissionError("The MCP request is not authenticated.")

        authenticated = self._authenticator.authenticate(
            bearer_token=parts[1],
            business_selector=business_selector,
            request_id=uuid.uuid4().hex,
            correlation_id=uuid.uuid4().hex,
            disclosure_purpose=disclosure_purpose,
        )
        if idempotency_key is None:
            return authenticated
        execution = replace(authenticated.execution, idempotency_key=idempotency_key)
        if hasattr(authenticated, "context"):
            return replace(
                authenticated,
                context=replace(authenticated.context, execution=execution),
            )
        # Small provider-neutral test doubles may expose only execution.
        return replace(authenticated, execution=execution)
