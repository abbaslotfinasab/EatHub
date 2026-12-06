"""Contract and disclosure tests for the local public-read MCP server."""

import asyncio
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from capabilities.types import CapabilityError
from mcp import Client
from mcp_sdk_spike.public_read_server import (
    _DevelopmentRateLimiter, _menu, _restaurant, server,
)


class PublicReadMcpContractTests(unittest.TestCase):
    def test_only_five_public_read_tools_are_advertised(self):
        async def run():
            async with Client(server, mode="auto") as client:
                listed = await client.list_tools()
                self.assertEqual(
                    {tool.name for tool in listed.tools},
                    {
                        "restaurant.discover",
                        "restaurant.get_profile",
                        "menu.get_public",
                        "menu.search_items",
                        "menu.get_item",
                    },
                )
                self.assertTrue(all(tool.annotations.read_only_hint for tool in listed.tools))

        asyncio.run(run())

    def test_development_rate_limiter_uses_a_rolling_window(self):
        limiter = _DevelopmentRateLimiter(limit=2, window_seconds=60)
        context = SimpleNamespace(
            actor=SimpleNamespace(
                actor_type=SimpleNamespace(value="anonymous_customer")
            )
        )
        with patch(
            "mcp_sdk_spike.public_read_server.time.monotonic",
            side_effect=[100.0, 101.0, 102.0, 161.0],
        ):
            limiter.check(rate_limit_class="public_read", context=context)
            limiter.check(rate_limit_class="public_read", context=context)
            with self.assertRaises(CapabilityError):
                limiter.check(rate_limit_class="public_read", context=context)
            # The first call has expired at t=161, so the limiter admits again.
            limiter.check(rate_limit_class="public_read", context=context)

    def test_restaurant_projection_contains_only_public_fields(self):
        value = SimpleNamespace(
            id=5, name="Cafe", slug="cafe", description="Public",
            logo=None, address="Main Street", private_tax_id="must-not-leak",
        )
        self.assertEqual(
            _restaurant(value),
            {
                "id": 5, "name": "Cafe", "slug": "cafe",
                "description": "Public", "logo": None, "address": "Main Street",
            },
        )

    def test_menu_projection_excludes_internal_business_product_and_recipe_data(self):
        restaurant = SimpleNamespace(
            id=5, name="Cafe", slug="cafe", description=None,
            logo=None, address=None, business_secret="must-not-leak",
        )
        item = SimpleNamespace(
            id=17, name="Soup", description=None, price=Decimal("8.50"),
            image_url=None, is_available=True, business_id=5,
            product_id=900, recipe_id=901,
        )
        menu = SimpleNamespace(
            id=12, name="Lunch", category="Food", description=None,
            sort_order=1, items=(item,), business_id=5, created_at="private",
        )
        result = _menu(SimpleNamespace(restaurant=restaurant, menus=(menu,)))
        self.assertEqual(result["restaurant"]["name"], "Cafe")
        self.assertEqual(result["menus"][0]["items"][0]["price"], "8.50")
        self.assertNotIn("business_id", result["menus"][0])
        self.assertNotIn("product_id", result["menus"][0]["items"][0])
        self.assertNotIn("recipe_id", result["menus"][0]["items"][0])
        self.assertNotIn("business_secret", result["restaurant"])


if __name__ == "__main__":
    unittest.main()
