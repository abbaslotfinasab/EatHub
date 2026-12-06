"""Local, read-only MCP server for exercising EatHub's public menu capabilities.

This is a development harness, not a production endpoint. It uses ephemeral
rate limiting and audit storage and exposes only public restaurant/menu reads.
Do not deploy it or use it for authenticated or write operations.
"""
from __future__ import annotations

import os
import uuid
from collections import defaultdict
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from typing import Any, Mapping
from datetime import date, datetime

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "EatHub.settings")

import django

django.setup()

from mcp.server import Server, ServerRequestContext
from mcp.types import CallToolRequestParams, ListToolsResult, PaginatedRequestParams
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext, ActorType, Availability, Effect, ExecutionContext,
    IdempotencyMode, Risk, TenantContext, TenantMode,
)
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from products.application.discover_public_restaurants import DiscoverPublicRestaurants
from products.application.get_public_restaurant_profile import GetPublicRestaurantProfile
from products.application.get_public_restaurant_menu import GetPublicRestaurantMenu
from products.application.search_public_menu_items import SearchPublicMenuItems
from products.application.get_public_menu_item import GetPublicMenuItem
from products.infrastructure.django.menu_read_repository import DjangoMenuReadRepository


def _json_value(value: Any) -> Any:
    if is_dataclass(value):
        return {key: _json_value(item) for key, item in asdict(value).items()}
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


class _DevelopmentAuditSink:
    """Process-local audit collector for local testing only."""

    def __init__(self) -> None:
        self.events = []

    def record(self, event) -> None:
        self.events.append(event)
        # Keep the harness bounded; never log customer or raw request payloads.
        if len(self.events) > 1000:
            del self.events[:500]


class _DevelopmentRateLimiter:
    """Small process-local limiter; replace with a durable shared backend in production."""

    def __init__(self, limit: int = 60) -> None:
        self.limit = limit
        self.counts = defaultdict(int)

    def check(self, *, rate_limit_class: str, context: ExecutionContext) -> None:
        key = (rate_limit_class, context.actor.actor_type.value)
        self.counts[key] += 1
        if self.counts[key] > self.limit:
            from capabilities.types import CapabilityError
            raise CapabilityError(
                "RATE_LIMITED", "Too many requests. Try again shortly.", retryable=True
            )


class _AnonymousPublicContextFactory:
    """Creates a public anonymous context; accepts no model-supplied authority."""

    def resolve(self, _request_context: ServerRequestContext) -> ExecutionContext:
        request_id = str(uuid.uuid4())
        return ExecutionContext(
            actor=ActorContext(actor_type=ActorType.ANONYMOUS_CUSTOMER),
            tenant=TenantContext(),
            channel="mcp",
            disclosure_purpose="public_restaurant_discovery",
            request_id=request_id,
            correlation_id=request_id,
        )


def _restaurant(value) -> dict[str, Any]:
    # Explicit public projection: never serialize ORM/domain objects wholesale.
    return {
        "id": value.id,
        "name": value.name,
        "slug": value.slug,
        "description": value.description,
        "logo": value.logo,
        "address": value.address,
    }


def _public_menu_item(value) -> dict[str, Any]:
    return {
        "id": value.id,
        "name": value.name,
        "description": value.description,
        "price": format(value.price, "f"),
        "image_url": value.image_url,
        "is_available": value.is_available,
    }


def _menu(value) -> dict[str, Any]:
    # Deliberately omit business_id, product/recipe identifiers and timestamps.
    return {
        "restaurant": _restaurant(value.restaurant),
        "menus": [
            {
                "id": menu.id,
                "name": menu.name,
                "category": menu.category,
                "description": menu.description,
                "sort_order": menu.sort_order,
                "items": [_public_menu_item(item) for item in menu.items],
            }
            for menu in value.menus
        ],
    }


def _discover(args: Mapping[str, Any], _context: ExecutionContext) -> Mapping[str, Any]:
    result = DiscoverPublicRestaurants(DjangoMenuReadRepository()).execute(
        query=args.get("query", ""),
        offset=(args.get("page", 1) - 1) * args.get("page_size", 10),
        limit=args.get("page_size", 10),
        page=args.get("page", 1),
        page_size=args.get("page_size", 10),
    )
    return {
        "count": result.count,
        "page": result.page,
        "page_size": result.page_size,
        "results": [_restaurant(item) for item in result.results],
    }


def _profile(args: Mapping[str, Any], _context: ExecutionContext) -> Mapping[str, Any]:
    result = GetPublicRestaurantProfile(DjangoMenuReadRepository()).execute(
        slug=args["slug"]
    )
    if result is None:
        from capabilities.types import CapabilityError
        raise CapabilityError("RESTAURANT_NOT_FOUND", "The restaurant was not found.")
    return {"restaurant": _restaurant(result)}


def _public_menu(args: Mapping[str, Any], _context: ExecutionContext) -> Mapping[str, Any]:
    result = GetPublicRestaurantMenu(DjangoMenuReadRepository()).execute(slug=args["slug"])
    if result is None:
        from capabilities.types import CapabilityError
        raise CapabilityError("RESTAURANT_NOT_FOUND", "The restaurant was not found.")
    return _menu(result)


def _search_items(args: Mapping[str, Any], _context: ExecutionContext) -> Mapping[str, Any]:
    page = args.get("page", 1)
    page_size = args.get("page_size", 20)
    result = SearchPublicMenuItems(DjangoMenuReadRepository()).execute(
        slug=args["slug"],
        query=args.get("query", ""),
        category=args.get("category", ""),
        offset=(page - 1) * page_size,
        limit=page_size,
        page=page,
        page_size=page_size,
    )
    if result is None:
        from capabilities.types import CapabilityError
        raise CapabilityError("RESTAURANT_NOT_FOUND", "The restaurant was not found.")
    return {
        "restaurant": _restaurant(result.restaurant),
        "count": result.count,
        "page": result.page,
        "page_size": result.page_size,
        "results": [
            {
                "id": item.id,
                "menu_id": item.menu_id,
                "menu_name": item.menu_name,
                "category": item.category,
                "name": item.name,
                "description": item.description,
                "price": format(item.price, "f"),
                "image_url": item.image_url,
                "is_available": item.is_available,
            }
            for item in result.results
        ],
    }


def _get_item(args: Mapping[str, Any], _context: ExecutionContext) -> Mapping[str, Any]:
    result = GetPublicMenuItem(DjangoMenuReadRepository()).execute(
        slug=args["slug"], item_id=args["item_id"]
    )
    if result is None:
        from capabilities.types import CapabilityError
        raise CapabilityError("MENU_ITEM_NOT_FOUND", "The available menu item was not found.")
    return {"item": {
        "id": result.id,
        "menu_id": result.menu_id,
        "menu_name": result.menu_name,
        "category": result.category,
        "name": result.name,
        "description": result.description,
        "price": format(result.price, "f"),
        "image_url": result.image_url,
        "is_available": result.is_available,
    }}


def _object_schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


def _page_schema(result_schema: dict[str, Any]) -> dict[str, Any]:
    return _object_schema(
        {
            "count": {"type": "integer", "minimum": 0},
            "page": {"type": "integer", "minimum": 1},
            "page_size": {"type": "integer", "minimum": 1},
            "results": {"type": "array", "items": result_schema},
        },
        ["count", "page", "page_size", "results"],
    )


STRING = {"type": "string"}
INTEGER = {"type": "integer", "minimum": 1}
PAGE = {"type": "integer", "minimum": 1, "maximum": 1000}
PAGE_SIZE = {"type": "integer", "minimum": 1, "maximum": 50}
RESTAURANT = _object_schema(
    {
        "id": INTEGER, "name": STRING, "slug": STRING,
        "description": {"type": ["string", "null"]},
        "logo": {"type": ["string", "null"]},
        "address": {"type": ["string", "null"]},
    },
    ["id", "name", "slug", "description", "logo", "address"],
)
MENU_ITEM = _object_schema(
    {
        "id": INTEGER, "menu_id": INTEGER, "menu_name": STRING,
        "category": STRING, "name": STRING,
        "description": {"type": ["string", "null"]},
        "price": STRING, "image_url": {"type": ["string", "null"]},
        "is_available": {"type": "boolean"},
    },
    ["id", "menu_id", "menu_name", "category", "name", "description",
     "price", "image_url", "is_available"],
)

registry = CapabilityRegistry()
definitions = [
    CapabilityDefinition(
        capability_id="restaurant.discover", version="1.0.0",
        summary="Discover public restaurants",
        description="Find active restaurants using a text query and pagination.",
        input_schema=_object_schema(
            {"query": {"type": "string", "maxLength": 120},
             "page": PAGE, "page_size": PAGE_SIZE}
        ),
        output_schema=_page_schema(RESTAURANT),
        handler=_discover, allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER, ActorType.CUSTOMER}),
        tenant_mode=TenantMode.PUBLIC, effect=Effect.READ, risk=Risk.LOW,
        idempotency=IdempotencyMode.NOT_APPLICABLE,
        allowed_disclosure_purposes=frozenset({"public_restaurant_discovery"}),
        rate_limit_class="public_read", availability=Availability.IMPLEMENTED,
    ),
    CapabilityDefinition(
        capability_id="restaurant.get_profile", version="1.0.0",
        summary="Get a public restaurant profile",
        description="Read the public profile of an active restaurant by its public slug.",
        input_schema=_object_schema({"slug": {"type": "string", "minLength": 1, "maxLength": 120}}, ["slug"]),
        output_schema=_object_schema({"restaurant": RESTAURANT}, ["restaurant"]),
        handler=_profile, allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER, ActorType.CUSTOMER}),
        tenant_mode=TenantMode.PUBLIC, effect=Effect.READ, risk=Risk.LOW,
        idempotency=IdempotencyMode.NOT_APPLICABLE,
        allowed_disclosure_purposes=frozenset({"public_restaurant_discovery"}),
        rate_limit_class="public_read", availability=Availability.IMPLEMENTED,
    ),
    CapabilityDefinition(
        capability_id="menu.get_public", version="1.0.0",
        summary="Get a restaurant's public menu",
        description="Read active menus and currently available items for an active restaurant.",
        input_schema=_object_schema({"slug": {"type": "string", "minLength": 1, "maxLength": 120}}, ["slug"]),
        output_schema=_object_schema(
            {"restaurant": RESTAURANT, "menus": {"type": "array", "items": _object_schema(
                {"id": INTEGER, "name": STRING, "category": STRING,
                 "description": {"type": ["string", "null"]},
                 "sort_order": {"type": "integer"},
                 "items": {"type": "array", "items": _object_schema(
                     {"id": INTEGER, "name": STRING,
                      "description": {"type": ["string", "null"]},
                      "price": STRING, "image_url": {"type": ["string", "null"]},
                      "is_available": {"type": "boolean"}},
                     ["id", "name", "description", "price", "image_url", "is_available"]
                 )}},
                ["id", "name", "category", "description", "sort_order", "items"]
            )}},
            ["restaurant", "menus"]
        ),
        handler=_public_menu, allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER, ActorType.CUSTOMER}),
        tenant_mode=TenantMode.PUBLIC, effect=Effect.READ, risk=Risk.LOW,
        idempotency=IdempotencyMode.NOT_APPLICABLE,
        allowed_disclosure_purposes=frozenset({"public_restaurant_discovery"}),
        rate_limit_class="public_read", availability=Availability.IMPLEMENTED,
    ),
    CapabilityDefinition(
        capability_id="menu.search_items", version="1.0.0",
        summary="Search public menu items",
        description="Search available items in one active restaurant menu by name, description or category.",
        input_schema=_object_schema(
            {"slug": {"type": "string", "minLength": 1, "maxLength": 120},
             "query": {"type": "string", "maxLength": 120},
             "category": {"type": "string", "maxLength": 120},
             "page": PAGE, "page_size": PAGE_SIZE}, ["slug"]
        ),
        output_schema=_object_schema(
            {"restaurant": RESTAURANT, "count": {"type": "integer"},
             "page": {"type": "integer"}, "page_size": {"type": "integer"},
             "results": {"type": "array", "items": MENU_ITEM}},
            ["restaurant", "count", "page", "page_size", "results"]
        ),
        handler=_search_items, allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER, ActorType.CUSTOMER}),
        tenant_mode=TenantMode.PUBLIC, effect=Effect.READ, risk=Risk.LOW,
        idempotency=IdempotencyMode.NOT_APPLICABLE,
        allowed_disclosure_purposes=frozenset({"public_restaurant_discovery"}),
        rate_limit_class="public_read", availability=Availability.IMPLEMENTED,
    ),
    CapabilityDefinition(
        capability_id="menu.get_item", version="1.0.0",
        summary="Get a public menu item",
        description="Read one currently available menu item belonging to the restaurant identified by slug.",
        input_schema=_object_schema(
            {"slug": {"type": "string", "minLength": 1, "maxLength": 120},
             "item_id": INTEGER}, ["slug", "item_id"]
        ),
        output_schema=_object_schema({"item": MENU_ITEM}, ["item"]),
        handler=_get_item, allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER, ActorType.CUSTOMER}),
        tenant_mode=TenantMode.PUBLIC, effect=Effect.READ, risk=Risk.LOW,
        idempotency=IdempotencyMode.NOT_APPLICABLE,
        allowed_disclosure_purposes=frozenset({"public_restaurant_discovery"}),
        rate_limit_class="public_read", availability=Availability.IMPLEMENTED,
    ),
]
for definition in definitions:
    registry.register(definition)

audit_sink = _DevelopmentAuditSink()
rate_limiter = _DevelopmentRateLimiter()
dispatcher = CapabilityDispatcher(
    registry=registry,
    validator=JsonSchema202012Validator(),
    policy=CapabilityPolicy(),
    audit_sink=audit_sink,
    rate_limiter=rate_limiter,
)
adapter = McpCapabilityAdapter(
    registry=registry,
    dispatcher=dispatcher,
    context_factory=_AnonymousPublicContextFactory(),
    schema_validator=JsonSchema202012Validator(),
    publication_allowlist={
        definition.capability_id: (definition.capability_id, definition.version)
        for definition in definitions
    },
)
server = adapter.build_server(name="EatHub Public Read MCP")
app = server.streamable_http_app(streamable_http_path="/mcp")


def main() -> None:
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001, log_level="info")


if __name__ == "__main__":
    main()
