"""Security and contract tests for the isolated MCP capability adapter."""

import asyncio
import unittest
import threading
from dataclasses import dataclass
from types import SimpleNamespace

from mcp import Client

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext,
    ActorType,
    Availability,
    Effect,
    ExecutionContext,
    Risk,
    TenantContext,
    TenantMode,
)
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from mcp_sdk_spike.token_validation_contract import (
    OAuthScopePolicy,
    OAuthScopeRequirement,
)


@dataclass(frozen=True)
class _Result:
    data: dict


class _Dispatcher:
    def __init__(self):
        self.calls = []
        self.thread_ids = []

    def invoke(self, **kwargs):
        self.thread_ids.append(threading.get_ident())
        self.calls.append(kwargs)
        return _Result(data={"items": [{"id": "menu-1"}]})


class _ContextFactory:
    def __init__(self):
        self.thread_ids = []
        self.context = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.RESTAURANT_MEMBER,
                actor_id="user-7",
                permissions=frozenset({"menu.read"}),
            ),
            tenant=TenantContext(business_id="business-3"),
            channel="mcp",
            disclosure_purpose="restaurant_service",
            request_id="request-1",
            correlation_id="correlation-1",
        )

    def resolve(self, _request_context):
        self.thread_ids.append(threading.get_ident())
        return SimpleNamespace(execution=self.context, oauth_scopes=frozenset({"menu:read"}))


def _definition(*, availability=Availability.IMPLEMENTED):
    return CapabilityDefinition(
        capability_id="menu.search_items",
        version="1.0.0",
        summary="Search menu items",
        description="Search the current restaurant menu.",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string", "minLength": 1}},
            "required": ["query"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"items": {"type": "array", "items": {"type": "object"}}},
            "required": ["items"],
            "additionalProperties": False,
        },
        handler=lambda _payload, _context: {"items": []},
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.READ,
        risk=Risk.LOW,
        required_scopes=frozenset({"menu.read"}),
        allowed_disclosure_purposes=frozenset({"restaurant_service"}),
        availability=availability,
    )


class McpCapabilityAdapterTests(unittest.TestCase):
    def _build(self, *, availability=Availability.IMPLEMENTED, oauth_scopes=frozenset({"menu:read"})):
        registry = CapabilityRegistry()
        registry.register(_definition(availability=availability))
        dispatcher = _Dispatcher()
        context_factory = _ContextFactory()
        context_factory.resolve = lambda _ctx: (
            context_factory.thread_ids.append(threading.get_ident())
            or SimpleNamespace(
                execution=context_factory.context, oauth_scopes=oauth_scopes
            )
        )
        adapter = McpCapabilityAdapter(
            registry=registry,
            dispatcher=dispatcher,
            context_factory=context_factory,
            schema_validator=JsonSchema202012Validator(),
            oauth_scope_policy=OAuthScopePolicy((
                OAuthScopeRequirement(
                    capability_id="menu.search_items",
                    required_scopes=frozenset({"menu:read"}),
                ),
            )),
            publication_allowlist={
                "menu.search_items": ("menu.search_items", "1.0.0")
            },
        )
        return adapter, dispatcher

    def test_lists_only_explicitly_allowlisted_implemented_capabilities(self):
        async def run():
            adapter, _dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                listed = await client.list_tools()
                self.assertEqual(
                    [tool.name for tool in listed.tools],
                    ["menu.search_items"],
                )
                tool = listed.tools[0]
                self.assertTrue(tool.annotations.read_only_hint)
                self.assertFalse(tool.annotations.open_world_hint)

        asyncio.run(run())

    def test_dispatches_to_canonical_dispatcher_once(self):
        async def run():
            adapter, dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool(
                    "menu.search_items",
                    {"query": "pizza"},
                )
                self.assertFalse(result.is_error)
                self.assertEqual(
                    result.structured_content,
                    {"items": [{"id": "menu-1"}]},
                )
                self.assertEqual(len(dispatcher.calls), 1)
                self.assertEqual(
                    dispatcher.calls[0]["capability_id"],
                    "menu.search_items",
                )
                self.assertEqual(dispatcher.calls[0]["version"], "1.0.0")
                self.assertEqual(
                    dispatcher.calls[0]["context"].channel,
                    "mcp",
                )

        asyncio.run(run())

    def test_sync_context_and_dispatch_run_off_the_event_loop_thread(self):
        async def run():
            adapter, dispatcher = self._build()
            event_loop_thread = threading.get_ident()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool(
                    "menu.search_items",
                    {"query": "pizza"},
                )
            self.assertFalse(result.is_error)
            self.assertEqual(len(dispatcher.thread_ids), 1)
            self.assertNotEqual(dispatcher.thread_ids[0], event_loop_thread)
            self.assertNotEqual(
                adapter._context_factory.thread_ids,
                [event_loop_thread],
            )
            self.assertEqual(
                adapter._context_factory.thread_ids,
                dispatcher.thread_ids,
            )

        asyncio.run(run())

    def test_rejects_authority_fields_before_dispatch(self):
        async def run():
            adapter, dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool(
                    "menu.search_items",
                    {"query": "pizza", "business_id": "attacker-business"},
                )
                self.assertTrue(result.is_error)
                self.assertEqual(
                    result.structured_content["error"]["code"],
                    "VALIDATION_ERROR",
                )
                self.assertEqual(dispatcher.calls, [])

        asyncio.run(run())

    def test_missing_oauth_scope_is_denied_before_dispatch(self):
        async def run():
            adapter, dispatcher = self._build(oauth_scopes=frozenset())
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool("menu.search_items", {"query": "pizza"})
                self.assertTrue(result.is_error)
                self.assertEqual(result.structured_content["error"]["code"], "OAUTH_SCOPE_DENIED")
                self.assertEqual(dispatcher.calls, [])
        asyncio.run(run())

    def test_authentication_failure_is_not_reported_as_retryable_internal_error(self):
        async def run():
            adapter, dispatcher = self._build()
            adapter._context_factory.resolve = lambda _ctx: (_ for _ in ()).throw(
                PermissionError("do not leak provider or session details")
            )
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool("menu.search_items", {"query": "pizza"})
                self.assertTrue(result.is_error)
                error = result.structured_content["error"]
                self.assertEqual(error["code"], "AUTHENTICATION_REQUIRED")
                self.assertFalse(error["retryable"])
                self.assertNotIn("provider", error["message"])
                self.assertEqual(dispatcher.calls, [])
        asyncio.run(run())

    def test_canonical_schema_is_validated_before_dispatch(self):
        async def run():
            adapter, dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool(
                    "menu.search_items",
                    {"query": 123},
                )
                self.assertTrue(result.is_error)
                self.assertEqual(
                    result.structured_content["error"]["code"],
                    "VALIDATION_ERROR",
                )
                self.assertEqual(dispatcher.calls, [])

        asyncio.run(run())

    def test_proposed_capability_is_not_published(self):
        async def run():
            adapter, _dispatcher = self._build(
                availability=Availability.PROPOSED
            )
            async with Client(adapter.build_server(), mode="auto") as client:
                listed = await client.list_tools()
                self.assertEqual(listed.tools, [])

        asyncio.run(run())

    def test_unknown_tool_is_not_dispatched(self):
        async def run():
            adapter, dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool("menu.delete_everything", {})
                self.assertTrue(result.is_error)
                self.assertEqual(
                    result.structured_content["error"]["code"],
                    "CAPABILITY_NOT_PUBLISHED",
                )
                self.assertEqual(dispatcher.calls, [])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
