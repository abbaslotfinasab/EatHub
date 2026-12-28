from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from accounts.capabilities.business_menu_read import (
    DISCLOSURE_PURPOSE, VERSION, build_business_menu_read_capability_registry,
)
from capabilities.types import ActorContext, ActorType, CapabilityError, ExecutionContext, TenantContext


def make_context(*, business_id="12", permissions=frozenset({"products.view"})):
    return ExecutionContext(
        actor=ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id="7", permissions=permissions),
        tenant=TenantContext(business_id=business_id),
        channel="mcp", disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1", correlation_id="correlation-1",
    )


def menu(menu_id=3):
    return SimpleNamespace(
        id=menu_id, name="Lunch", category="Food", description=None,
        sort_order=1, is_active=True,
        items=(SimpleNamespace(
            id=8, name="Soup", description="Daily soup", price=Decimal("12.50"),
            is_available=True, product_id=99, recipe_id=77,
        ),),
    )


class BusinessMenuReadCapabilityTests(TestCase):
    def setUp(self):
        self.list_calls, self.get_calls = [], []
        self.registry = build_business_menu_read_capability_registry(
            list_use_case=lambda **kwargs: self.list_calls.append(kwargs) or [menu()],
            get_use_case=lambda **kwargs: self.get_calls.append(kwargs) or menu(kwargs["menu_id"]),
        )

    def test_registers_versioned_read_only_tenant_capabilities(self):
        listed = self.registry.resolve("menus.list", VERSION)
        detail = self.registry.resolve("menus.get", VERSION)
        self.assertEqual(listed.effect.value, "read")
        self.assertEqual(detail.effect.value, "read")
        self.assertEqual(listed.tenant_mode.value, "required")
        self.assertEqual(detail.tenant_mode.value, "required")

    def test_list_uses_trusted_business_and_minimized_dto(self):
        result = self.registry.resolve("menus.list", VERSION).handler({}, make_context())
        self.assertEqual(self.list_calls, [{"business_id": 12}])
        self.assertEqual(result["menus"][0]["items"][0], {
            "id": 8, "name": "Soup", "description": "Daily soup",
            "price": "12.50", "is_available": True,
        })
        self.assertNotIn("business_id", result["menus"][0]["items"][0])
        self.assertNotIn("product_id", result["menus"][0]["items"][0])
        self.assertNotIn("recipe_id", result["menus"][0]["items"][0])

    def test_get_is_scoped_to_trusted_business_and_requested_menu(self):
        result = self.registry.resolve("menus.get", VERSION).handler(
            {"menu_id": 21}, make_context()
        )
        self.assertEqual(self.get_calls, [{"business_id": 12, "menu_id": 21}])
        self.assertEqual(result["menu"]["id"], 21)

    def test_missing_permission_or_tenant_fails_closed(self):
        handler = self.registry.resolve("menus.list", VERSION).handler
        with self.assertRaises(CapabilityError) as denied:
            handler({}, make_context(permissions=frozenset()))
        self.assertEqual(denied.exception.code, "PERMISSION_DENIED")
        with self.assertRaises(CapabilityError) as invalid:
            handler({}, make_context(business_id=None))
        self.assertEqual(invalid.exception.code, "TENANT_CONTEXT_INVALID")

    def test_missing_menu_is_not_disclosed_as_cross_tenant(self):
        registry = build_business_menu_read_capability_registry(
            list_use_case=lambda **_: [],
            get_use_case=lambda **_: None,
        )
        with self.assertRaises(CapabilityError) as missing:
            registry.resolve("menus.get", VERSION).handler(
                {"menu_id": 999}, make_context()
            )
        self.assertEqual(missing.exception.code, "MENU_NOT_FOUND")
