"""Isolated MCP adapter that delegates every call to CapabilityDispatcher.

This module is a composition spike only. It does not authenticate HTTP requests,
mount an ASGI route, or publish a production MCP endpoint. A trusted context
factory must be supplied by a future reviewed authentication boundary.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import Mapping, Protocol

from asgiref.sync import sync_to_async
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

from capabilities.types import (
    Availability,
    CapabilityError,
    ConfirmationMode,
    Effect,
    ExecutionContext,
    IdempotencyMode,
)


class AuthenticatedMcpContext(Protocol):
    """Minimal trusted result from OAuth + identity + tenant resolution."""

    execution: ExecutionContext
    oauth_scopes: frozenset[str]


class TrustedMcpContextFactory(Protocol):
    """Build context only from verified server-side request state, never tool args."""

    def resolve(self, request_context: ServerRequestContext) -> AuthenticatedMcpContext:
        ...


class McpCapabilityAdapter:
    """Expose an explicit allow-list of implemented canonical capabilities."""

    _FORBIDDEN_AUTHORITY_FIELDS = frozenset(
        {
            "actor_id",
            "user_id",
            "request_id",
            "correlation_id",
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
        confirmation_coordinator=None,
    ) -> None:
        self._registry = registry
        self._dispatcher = dispatcher
        self._context_factory = context_factory
        self._schema_validator = schema_validator
        self._oauth_scope_policy = oauth_scope_policy
        self._confirmation_coordinator = confirmation_coordinator
        self._published: dict[str, CapabilityDefinition] = {}

        for tool_name, (capability_id, version) in publication_allowlist.items():
            if tool_name != capability_id:
                raise ValueError("MCP tool names must preserve the canonical capability ID.")
            definition = registry.resolve(capability_id, version)
            if definition.availability == Availability.IMPLEMENTED:
                pass
            elif not (
                definition.availability == Availability.CONFIRMATION_ONLY
                and confirmation_coordinator is not None
                and definition.effect == Effect.WRITE
                and definition.confirmation != ConfirmationMode.NONE
            ):
                continue
            if tool_name in self._published:
                raise ValueError("Duplicate MCP tool publication mapping.")
            self._published[tool_name] = definition

    async def list_tools(
        self,
        _ctx: ServerRequestContext,
        _params: PaginatedRequestParams | None,
    ) -> ListToolsResult:
        tools = []
        for name, definition in sorted(self._published.items()):
            input_schema = deepcopy(dict(definition.input_schema))
            if definition.idempotency == IdempotencyMode.REQUIRED:
                input_schema.setdefault("properties", {})["idempotency_key"] = {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 200,
                    "description": "Opaque operation key used only for safe retry and deduplication.",
                }
                if definition.idempotency == IdempotencyMode.REQUIRED:
                    required = list(input_schema.get("required", []))
                    if "idempotency_key" not in required:
                        required.append("idempotency_key")
                    input_schema["required"] = required
            tools.append(
                Tool(
                    name=name,
                    title=definition.summary,
                    description=definition.description,
                    input_schema=input_schema,
                    output_schema=deepcopy(dict(definition.output_schema)),
                    annotations=ToolAnnotations(
                        read_only_hint=definition.effect == Effect.READ,
                        destructive_hint=definition.effect == Effect.WRITE,
                        idempotent_hint=definition.idempotency != IdempotencyMode.NOT_APPLICABLE,
                        open_world_hint=False,
                    ),
                )
            )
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

            # Idempotency keys are caller-supplied operation identifiers, not
            # authority. Accept them at the transport edge, move them into the
            # trusted invocation envelope, and never pass them to domain DTOs.
            invocation_arguments = dict(arguments)
            supplied_idempotency_key = invocation_arguments.pop("idempotency_key", None)
            if (
                definition.idempotency == IdempotencyMode.REQUIRED
                and supplied_idempotency_key is None
            ):
                raise CapabilityError(
                    "IDEMPOTENCY_KEY_REQUIRED",
                    "An idempotency key is required for this operation.",
                )
            if supplied_idempotency_key is not None:
                if definition.idempotency != IdempotencyMode.REQUIRED:
                    raise CapabilityError(
                        "VALIDATION_ERROR",
                        "This operation uses server-managed idempotency.",
                    )
                if (
                    not isinstance(supplied_idempotency_key, str)
                    or not supplied_idempotency_key.strip()
                    or len(supplied_idempotency_key) > 200
                ):
                    raise CapabilityError(
                        "VALIDATION_ERROR",
                        "The idempotency key is invalid.",
                    )
                execution_context = replace(
                    execution_context,
                    idempotency_key=supplied_idempotency_key.strip(),
                )

            # The low-level SDK does not validate inputSchema. Validate against
            # the canonical schema here, then let Dispatcher revalidate it.
            self._schema_validator.validate(invocation_arguments, definition.input_schema)

            if (
                definition.effect == Effect.WRITE
                and definition.confirmation != ConfirmationMode.NONE
                and execution_context.confirmation is None
            ):
                if self._confirmation_coordinator is None:
                    raise CapabilityError(
                        "CONFIRMATION_REQUIRED",
                        "This operation requires confirmation in EatHub before it can execute.",
                    )
                normalized_input = self._dispatcher.prepare_confirmation_request(
                    capability_id=definition.capability_id,
                    version=definition.version,
                    input_data=invocation_arguments,
                    context=execution_context,
                )
                pending = self._confirmation_coordinator.create_pending_confirmation(
                    capability_id=definition.capability_id,
                    version=definition.version,
                    input_data=dict(normalized_input),
                    context=execution_context,
                    effect=definition.effect,
                )
                return CallToolResult(
                    content=[
                        TextContent(
                            type="text",
                            text="Review and approve this operation in EatHub to continue.",
                        )
                    ],
                    structured_content=pending,
                    is_error=False,
                )

            result = self._dispatcher.invoke(
                capability_id=definition.capability_id,
                version=definition.version,
                input_data=invocation_arguments,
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
