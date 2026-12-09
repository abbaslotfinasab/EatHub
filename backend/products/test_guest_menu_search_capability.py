from decimal import Decimal

from django.test import TestCase

from accounts.models import Business
from capabilities.types import (
    ActorContext, ActorType, ExecutionContext, TenantContext,
)
from products.capabilities.menu_search import build_guest_menu_search_capability
from products.infrastructure.django.menu_read_repository import DjangoMenuReadRepository
from products.models import Menu, MenuItem


class GuestMenuSearchCapabilityTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Table Menu Business")
        self.other_business = Business.objects.create(name="Other Table Menu Business")
        self.menu = Menu.objects.create(
            business=self.business, name="Lunch", category="Food", is_active=True,
        )
        self.other_menu = Menu.objects.create(
            business=self.other_business, name="Other", category="Food", is_active=True,
        )
        self.soup = MenuItem.objects.create(
            business=self.business, menu=self.menu, name="Tomato Soup",
            description="Fresh tomato soup", price=Decimal("8.50"), is_available=True,
        )
        self.unavailable = MenuItem.objects.create(
            business=self.business, menu=self.menu, name="Sold Out",
            price=Decimal("5.00"), is_available=False,
        )
        self.foreign = MenuItem.objects.create(
            business=self.other_business, menu=self.other_menu, name="Foreign Burger",
            price=Decimal("12.00"), is_available=True,
        )
        self.capability = build_guest_menu_search_capability(
            repository=DjangoMenuReadRepository(),
        )
        self.context = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.ANONYMOUS_CUSTOMER,
                actor_id="table-session:42",
            ),
            tenant=TenantContext(
                business_id=str(self.business.pk),
                table_session_id="42",
            ),
            channel="mcp",
            disclosure_purpose="customer_menu_browsing",
            request_id="request-menu-1",
            correlation_id="correlation-menu-1",
        )

    def test_returns_only_available_items_from_trusted_business(self):
        result = self.capability.handler({"query": "", "category": "", "limit": 10}, self.context)
        self.assertEqual([item["id"] for item in result["items"]], [self.soup.pk])
        self.assertEqual(result["items"][0]["price"], "8.50")
        self.assertFalse(result["has_more"])
        self.assertNotIn(self.foreign.pk, [item["id"] for item in result["items"]])
        self.assertNotIn(self.unavailable.pk, [item["id"] for item in result["items"]])

    def test_search_and_category_are_bounded_filters(self):
        result = self.capability.handler(
            {"query": "tomato", "category": "Food", "limit": 10}, self.context,
        )
        self.assertEqual([item["name"] for item in result["items"]], ["Tomato Soup"])
        empty = self.capability.handler(
            {"query": "tomato", "category": "Dessert", "limit": 10}, self.context,
        )
        self.assertEqual(empty["items"], [])

    def test_limit_fetches_one_extra_row_to_report_more_results(self):
        for index in range(3):
            MenuItem.objects.create(
                business=self.business, menu=self.menu, name=f"Dish {index}",
                price=Decimal("4.00"), is_available=True,
            )
        result = self.capability.handler(
            {"query": "", "category": "", "limit": 2}, self.context,
        )
        self.assertEqual(len(result["items"]), 2)
        self.assertTrue(result["has_more"])

    def test_handler_fails_closed_without_trusted_tenant(self):
        context = ExecutionContext(
            actor=self.context.actor,
            tenant=TenantContext(table_session_id="42"),
            channel="mcp",
            disclosure_purpose="customer_menu_browsing",
            request_id="request-menu-2",
            correlation_id="correlation-menu-2",
        )
        from capabilities.types import CapabilityError
        with self.assertRaises(CapabilityError) as raised:
            self.capability.handler({"query": "", "category": "", "limit": 10}, context)
        self.assertEqual(raised.exception.code, "TENANT_CONTEXT_INVALID")
