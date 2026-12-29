from unittest import TestCase

from mcp_sdk_spike.restaurant_member_orders_update_composition import (
    RESTAURANT_MEMBER_ORDERS_UPDATE_PUBLICATION_ALLOWLIST,
)


class RestaurantMemberOrdersUpdateCompositionTests(TestCase):
    def test_publication_allowlist_contains_only_versioned_order_update(self):
        self.assertEqual(
            RESTAURANT_MEMBER_ORDERS_UPDATE_PUBLICATION_ALLOWLIST,
            {"orders.update": ("orders.update", "1.0.0")},
        )
