"""Isolated MCP adapter that delegates every call to CapabilityDispatcher.

This module is a composition spike only. It does not authenticate HTTP requests,
mount an ASGI route, or publish a production MCP endpoint. A trusted context
factory must be supplied by a future reviewed authentication boundary.
"""
from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Mapping, Protocol

from asgiref.sync import sync_to_async
from django.db import transaction
from mcp.server import Server, ServerRequestContext
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
    ToolAnnotations,
)

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import SchemaValidator
from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError,
    OAuthScopeDeniedError,
    OAuthScopePolicy,
)

if TYPE_CHECKING:
    from capabilities.confirmation_coordinator import ConfirmationCoordinator

from capabilities.types import (
    Availability,
    CapabilityError,
    Effect,
    ExecutionContext,
)


class AuthenticatedMcpContext(Protocol):
    """Minimal trusted result from OAuth + identity + tenant resolution."""

    execution: ExecutionContext
    oauth_scopes: frozenset[str]


class TrustedMcpContextFactory(Protocol):
    """Build context only from verified server-side request state, never tool args."""

    def resolve(self, request_context: ServerRequestContext) -> AuthenticatedMcpContext:
        ...


_PENDING_CONFIRMATION_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "status", "capability", "version", "operation",
        "confirmation_url", "expires_at",
    ],
    "properties": {
        "status": {"type": "string", "const": "confirmation_required"},
        "capability": {"type": "string"},
        "version": {"type": "string"},
        "operation": {
            "type": "object",
            "additionalProperties": False,
            "required": ["title"],
            "oneOf": [
                {
                    "required": ["order_id", "target_status"],
                    "not": {"anyOf": [{"required": ["changes"]}, {"required": ["lines"]}]},
                },
                {
                    "required": ["changes"],
                    "not": {
                        "anyOf": [
                            {"required": ["order_id"]},
                            {"required": ["target_status"]},
                        ],
                    },
                    "properties": {
                        "changes": {
                            "type": "object", "minProperties": 1, "additionalProperties": False,
                            "properties": {
                                "name": {"type": "string", "maxLength": 255},
                                "number": {"type": "string", "maxLength": 20},
                                "address": {"type": "string", "maxLength": 2000},
                            },
                        },
                    },
                },
                {
                    "required": ["order_id", "changes"],
                    "not": {"required": ["target_status"]},
                    "properties": {
                        "changes": {
                            "type": "object", "minProperties": 1, "additionalProperties": False,
                            "properties": {
                                "table": {"type": ["integer", "null"], "minimum": 1},
                                "order_type": {"type": "string", "enum": ["dine_in", "takeaway", "delivery"]},
                                "notes": {"type": ["string", "null"], "maxLength": 2000},
                            },
                        },
                    },
                },
                {
                    "required": ["order_id", "lines"],
                    "not": {"anyOf": [{"required": ["target_status"]}, {"required": ["changes"]}]},
                    "properties": {
                        "lines": {
                            "type": "array", "minItems": 1, "maxItems": 100,
                            "items": {
                                "type": "object", "additionalProperties": False,
                                "required": ["requirement_id", "quantity"],
                                "properties": {
                                    "requirement_id": {"type": "integer", "minimum": 1},
                                    "quantity": {"type": "string", "pattern": "^(?:0|[1-9][0-9]{0,23})(?:\\.[0-9]{1,12})?$", "maxLength": 37},
                                    "unit": {"type": "string", "enum": ["kg", "g", "l", "ml", "pc", "pk"]},
                                },
                            },
                        },
                    },
                },
                {
                    "required": ["order_id", "target_order_status"],
                    "not": {"anyOf": [{"required": ["target_status"]}, {"required": ["changes"]}, {"required": ["lines"]}]},
                    "properties": {
                        "target_order_status": {"type": "string", "const": "cancelled"},
                        "payment_method": {"type": "string", "enum": ["cash", "card", "customer_account"]},
                        "amount": {"type": "string", "minLength": 1},
                        "amount_minor": {"type": "integer", "minimum": 1},
                        "currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
                        "reason": {"type": "string", "minLength": 1, "maxLength": 500},
                        "refund_reference": {"type": "string", "maxLength": 128},
                        "external_refund_confirmed": {"type": "boolean"},
                    },
                },
            ],
            "properties": {
                "title": {"type": "string"},
                "order_id": {"type": "integer", "minimum": 1},
                "target_status": {"type": "string"},
                "target_order_status": {"type": "string", "const": "cancelled"},
                "payment_method": {"type": "string", "enum": ["cash", "card", "customer_account"]},
                "amount": {"type": "string", "minLength": 1},
                "amount_minor": {"type": "integer", "minimum": 1},
                "currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
                "reason": {"type": "string", "minLength": 1, "maxLength": 500},
                "refund_reference": {"type": "string", "maxLength": 128},
                "external_refund_confirmed": {"type": "boolean"},
                "changes": {"type": "object", "minProperties": 1},
                "lines": {
                    "type": "array", "minItems": 1, "maxItems": 100,
                    "items": {
                        "type": "object", "additionalProperties": False,
                        "required": ["requirement_id", "quantity"],
                        "properties": {
                            "requirement_id": {"type": "integer", "minimum": 1},
                            "quantity": {"type": "string", "pattern": "^(?:0|[1-9][0-9]{0,23})(?:\\.[0-9]{1,12})?$", "maxLength": 37},
                            "unit": {"type": "string", "enum": ["kg", "g", "l", "ml", "pc", "pk"]},
                        },
                    },
                },
            },
        },
        "confirmation_url": {"type": "string", "format": "uri"},
        "expires_at": {"type": "string", "format": "date-time"},
    },
}


class McpCapabilityAdapter:
    """Expose an explicit allow-list of implemented canonical capabilities."""

    _FORBIDDEN_AUTHORITY_FIELDS = frozenset(
        {
            "actor_id",
            "user_id",
            "request_id",
            "correlation_id",
            "idempotency_key",
            "actor_type",
            "business_id",
            "tenant_id",
            "membership_id",
            "role",
            "role_id",
            "permissions",
            "scopes",
            "table_id",
            "table_session_id",
            "customer_id",
            "price",
            "subtotal",
            "tax",
            "discount",
            "total",
            "currency",
            "stock",
            "availability",
            "payment_status",
            "order_status",
            "raw_qr_token",
            "handoff_code",
            "confirmed",
            "consent",
            "confirmation",
        }
    )

    def __init__(
        self,
        *,
        registry: CapabilityRegistry,
        dispatcher: CapabilityDispatcher,
        context_factory: TrustedMcpContextFactory,
        schema_validator: SchemaValidator,
        oauth_scope_policy: OAuthScopePolicy,
        publication_allowlist: Mapping[str, tuple[str, str]],
        confirmation_coordinator: ConfirmationCoordinator | None = None,
        disclosure_purposes_by_capability: Mapping[str, str] | None = None,
    ) -> None:
        self._registry = registry
        self._dispatcher = dispatcher
        self._context_factory = context_factory
        self._schema_validator = schema_validator
        self._oauth_scope_policy = oauth_scope_policy
        self._confirmation_coordinator = confirmation_coordinator
        self._disclosure_purposes_by_capability = dict(disclosure_purposes_by_capability or {})
        self._published: dict[str, CapabilityDefinition] = {}

        for tool_name, (capability_id, version) in publication_allowlist.items():
            if tool_name != capability_id:
                raise ValueError("MCP tool names must preserve the canonical capability ID.")
            definition = registry.resolve(capability_id, version)
            if definition.availability == Availability.CONFIRMATION_ONLY:
                if confirmation_coordinator is None:
                    continue
            elif definition.availability != Availability.IMPLEMENTED:
                continue
            if tool_name in self._published:
                raise ValueError("Duplicate MCP tool publication mapping.")
            self._published[tool_name] = definition

        if self._disclosure_purposes_by_capability and set(self._disclosure_purposes_by_capability) != {
            definition.capability_id for definition in self._published.values()
        }:
            raise ValueError("Every published capability must have exactly one configured disclosure purpose.")
        for capability_id, purpose in self._disclosure_purposes_by_capability.items():
            definition = next(
                item for item in self._published.values()
                if item.capability_id == capability_id
            )
            if not isinstance(purpose, str) or not purpose.strip():
                raise ValueError("Capability disclosure purposes must be non-empty server-configured strings.")
            if purpose not in definition.allowed_disclosure_purposes:
                raise ValueError("A capability disclosure purpose must be explicitly allowed by that capability.")

    async def list_tools(
        self,
        _ctx: ServerRequestContext,
        _params: PaginatedRequestParams | None,
    ) -> ListToolsResult:
        tools = [
            Tool(
                name=name,
                title=definition.summary,
                description=definition.description,
                input_schema=deepcopy(dict(definition.input_schema)),
                output_schema=deepcopy(dict(
                    _PENDING_CONFIRMATION_OUTPUT_SCHEMA
                    if definition.availability == Availability.CONFIRMATION_ONLY
                    else definition.output_schema
                )),
                annotations=ToolAnnotations(
                    read_only_hint=definition.effect == Effect.READ,
                    destructive_hint=definition.effect == Effect.WRITE,
                    idempotent_hint=False,
                    open_world_hint=False,
                ),
            )
            for name, definition in sorted(self._published.items())
        ]
        return ListToolsResult(tools=tools)

    async def call_tool(
        self,
        ctx: ServerRequestContext,
        params: CallToolRequestParams,
    ) -> CallToolResult:
        # Django ORM and CapabilityDispatcher are synchronous. Keep the entire
        # synchronous invocation on one thread-sensitive worker; never execute
        # these calls directly on the MCP event-loop thread.
        return await sync_to_async(
            self._call_tool_sync,
            thread_sensitive=True,
        )(ctx, params)

    def _call_tool_sync(
        self,
        ctx: ServerRequestContext,
        params: CallToolRequestParams,
    ) -> CallToolResult:
        definition = self._published.get(params.name)
        if definition is None:
            return self._error(
                code="CAPABILITY_NOT_PUBLISHED",
                message="The requested tool is not available.",
                correlation_id="",
            )

        try:
            # This factory must consume only authenticated transport state.
            # Tool arguments are deliberately not passed to it.
            disclosure_purpose = self._disclosure_purposes_by_capability.get(definition.capability_id)
            if disclosure_purpose is not None:
                resolver = getattr(self._context_factory, "resolve_for_purpose", None)
                if not callable(resolver):
                    raise PermissionError("Capability-scoped disclosure is not supported by this context factory.")
                authenticated_context = resolver(ctx, disclosure_purpose)
            else:
                authenticated_context = self._context_factory.resolve(ctx)
            execution_context = authenticated_context.execution
            if execution_context.channel != "mcp":
                raise CapabilityError(
                    "INVOCATION_CONTEXT_INVALID",
                    "The MCP invocation context is invalid.",
                )

            # OAuth grants and EatHub RBAC permissions are separate gates.
            self._oauth_scope_policy.authorize(
                capability_id=definition.capability_id,
                granted_scopes=authenticated_context.oauth_scopes,
            )

            arguments = params.arguments or {}
            if not isinstance(arguments, Mapping):
                raise CapabilityError(
                    "VALIDATION_ERROR",
                    "Tool arguments must be an object.",
                )
            if self._FORBIDDEN_AUTHORITY_FIELDS.intersection(arguments):
                raise CapabilityError(
                    "VALIDATION_ERROR",
                    "Tool arguments contain server-controlled fields.",
                )
            # The low-level SDK does not validate inputSchema. Validate against
            # the canonical schema here, then let Dispatcher revalidate it.
            self._schema_validator.validate(arguments, definition.input_schema)

            if definition.availability == Availability.CONFIRMATION_ONLY:
                if self._confirmation_coordinator is None:
                    raise CapabilityError(
                        "CONFIRMATION_NOT_AVAILABLE",
                        "This capability cannot create a confirmation request.",
                    )
                prepared_definition, normalized_input = self._dispatcher.prepare_confirmation_request(
                    capability_id=definition.capability_id,
                    version=definition.version,
                    input_data=arguments,
                    context=execution_context,
                )
                # The durable challenge and pending audit event must commit
                # together. A failed audit write must not leave an orphaned
                # challenge whose URL was never returned to the MCP caller.
                with transaction.atomic():
                    pending = self._confirmation_coordinator.create_pending_confirmation(
                        capability_id=prepared_definition.capability_id,
                        version=prepared_definition.version,
                        input_data=normalized_input,
                        context=execution_context,
                        effect=prepared_definition.effect,
                    )
                    self._dispatcher.record_confirmation_pending(
                        definition=prepared_definition,
                        context=execution_context,
                    )
                return CallToolResult(
                    content=[
                        TextContent(
                            type="text",
                            text="Explicit approval is required in EatHub before this operation can execute.",
                        )
                    ],
                    structured_content=dict(pending),
                    is_error=False,
                )

            result = self._dispatcher.invoke(
                capability_id=definition.capability_id,
                version=definition.version,
                input_data=arguments,
                context=execution_context,
            )
            return CallToolResult(
                content=[
                    TextContent(type="text", text="The capability completed successfully.")
                ],
                structured_content=dict(result.data),
                is_error=False,
            )
        except (PermissionError, AccessTokenValidationError):
            correlation_id = (
                execution_context.correlation_id
                if "execution_context" in locals()
                else ""
            )
            return self._error(
                code="AUTHENTICATION_REQUIRED",
                message="The MCP request is not authorized.",
                correlation_id=correlation_id,
            )
        except OAuthScopeDeniedError:
            correlation_id = (
                execution_context.correlation_id
                if "execution_context" in locals()
                else ""
            )
            return self._error(
                code="OAUTH_SCOPE_DENIED",
                message="The access token lacks a required OAuth scope.",
                correlation_id=correlation_id,
            )
        except CapabilityError as error:
            correlation_id = (
                execution_context.correlation_id
                if "execution_context" in locals()
                else ""
            )
            return self._error(
                code=error.code,
                message=error.message,
                correlation_id=correlation_id,
                retryable=error.retryable,
            )
        except Exception:
            correlation_id = (
                execution_context.correlation_id
                if "execution_context" in locals()
                else ""
            )
            return self._error(
                code="INTERNAL_ERROR",
                message="The requested capability could not be completed.",
                correlation_id=correlation_id,
                retryable=True,
            )

    @staticmethod
    def _error(
        *,
        code: str,
        message: str,
        correlation_id: str,
        retryable: bool = False,
    ) -> CallToolResult:
        return CallToolResult(
            content=[TextContent(type="text", text=message)],
            structured_content={
                "error": {
                    "code": code,
                    "message": message,
                    "retryable": retryable,
                    "correlation_id": correlation_id,
                }
            },
            is_error=True,
        )

    def build_server(self, *, name: str = "EatHub MCP Capability Adapter") -> Server:
        return Server(
            name,
            version="0.0.0-spike",
            on_list_tools=self.list_tools,
            on_call_tool=self.call_tool,
        )
