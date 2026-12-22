from decimal import Decimal

from django.test import TestCase

from accounts.models import Business
from capabilities.types import (
    ActorContext, ActorType, ExecutionContext, TenantContext,
)
from products.capabilities.menu_search import (
    build_guest_menu_capability_registry,
    build_guest_menu_search_capability,
)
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
        result = self.capability.handler({"query": "", "category": "", "limit": 10, "offset": 0}, self.context)
        self.assertEqual([item["id"] for item in result["items"]], [self.soup.pk])
        self.assertEqual(result["items"][0]["price"], "8.50")
        self.assertFalse(result["has_more"])
        self.assertNotIn(self.foreign.pk, [item["id"] for item in result["items"]])
        self.assertNotIn(self.unavailable.pk, [item["id"] for item in result["items"]])

    def test_search_and_category_are_bounded_filters(self):
        result = self.capability.handler(
            {"query": "tomato", "category": "Food", "limit": 10, "offset": 0}, self.context,
        )
        self.assertEqual([item["name"] for item in result["items"]], ["Tomato Soup"])
        empty = self.capability.handler(
            {"query": "tomato", "category": "Dessert", "limit": 10, "offset": 0}, self.context,
        )
        self.assertEqual(empty["items"], [])

    def test_limit_fetches_one_extra_row_to_report_more_results(self):
        for index in range(3):
            MenuItem.objects.create(
                business=self.business, menu=self.menu, name=f"Dish {index}",
                price=Decimal("4.00"), is_available=True,
            )
        result = self.capability.handler(
            {"query": "", "category": "", "limit": 2, "offset": 0}, self.context,
        )
        self.assertEqual(len(result["items"]), 2)
        self.assertTrue(result["has_more"])
        self.assertEqual(result["next_offset"], 2)
        second_page = self.capability.handler(
            {"query": "", "category": "", "limit": 2, "offset": 2}, self.context,
        )
        self.assertFalse(second_page["has_more"])
        self.assertIsNone(second_page["next_offset"])
        self.assertTrue(set(row["id"] for row in result["items"]).isdisjoint(
            row["id"] for row in second_page["items"]
        ))

    def test_menu_search_is_allowed_during_customer_cart_management_flow(self):
        self.assertIn(
            "customer_cart_management",
            self.capability.allowed_disclosure_purposes,
        )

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


    def test_dispatcher_executes_guest_menu_read_inside_session_guard(self):
        from datetime import timedelta
        from django.utils import timezone
        from capabilities.django_composition import build_django_capability_dispatcher
        from table_context.models import Table, TableQrCredential, TableSession

        class RateLimiter:
            def check(self, **_kwargs):
                return None

        table = Table.objects.create(business=self.business, label="MENU-01")
        credential = TableQrCredential.objects.create(
            table=table,
            token_digest="e" * 64,
            key_version="v1",
            issued_at=timezone.now(),
        )
        session = TableSession.objects.create(
            qr_credential=credential,
            session_token_digest="f" * 64,
            session_key_version="v1",
            token_issued_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=20),
        )
        context = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.ANONYMOUS_CUSTOMER,
                actor_id=f"table-session:{session.pk}",
            ),
            tenant=TenantContext(
                business_id=str(self.business.pk),
                table_session_id=str(session.pk),
            ),
            channel="mcp",
            disclosure_purpose="customer_menu_browsing",
            request_id="request-guarded-menu-1",
            correlation_id="correlation-guarded-menu-1",
        )
        registry = build_guest_menu_capability_registry(
            repository=DjangoMenuReadRepository(),
        )
        dispatcher = build_django_capability_dispatcher(
            registry=registry,
            rate_limiter=RateLimiter(),
        )

        result = dispatcher.invoke(
            capability_id="menu.search_items",
            version="1.0.0",
            input_data={"query": "tomato", "category": "Food", "limit": 5, "offset": 0},
            context=context,
        )

        self.assertEqual([row["id"] for row in result.data["items"]], [self.soup.pk])
        self.assertFalse(result.data["has_more"])

    def test_dispatcher_rejects_menu_read_after_session_revocation(self):
        from datetime import timedelta
        from django.utils import timezone
        from capabilities.django_composition import build_django_capability_dispatcher
        from capabilities.types import CapabilityError
        from table_context.models import Table, TableQrCredential, TableSession

        class RateLimiter:
            def check(self, **_kwargs):
                return None

        table = Table.objects.create(business=self.business, label="MENU-02")
        credential = TableQrCredential.objects.create(
            table=table,
            token_digest="g" * 64,
            key_version="v1",
            issued_at=timezone.now(),
        )
        session = TableSession.objects.create(
            qr_credential=credential,
            session_token_digest="h" * 64,
            session_key_version="v1",
            token_issued_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=20),
            revoked_at=timezone.now(),
        )
        context = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.ANONYMOUS_CUSTOMER,
                actor_id=f"table-session:{session.pk}",
            ),
            tenant=TenantContext(
                business_id=str(self.business.pk),
                table_session_id=str(session.pk),
            ),
            channel="mcp",
            disclosure_purpose="customer_menu_browsing",
            request_id="request-guarded-menu-2",
            correlation_id="correlation-guarded-menu-2",
        )
        registry = build_guest_menu_capability_registry(
            repository=DjangoMenuReadRepository(),
        )
        dispatcher = build_django_capability_dispatcher(
            registry=registry,
            rate_limiter=RateLimiter(),
        )

        with self.assertRaises(CapabilityError):
            dispatcher.invoke(
                capability_id="menu.search_items",
                version="1.0.0",
                input_data={"query": "", "category": "", "limit": 5, "offset": 0},
                context=context,
            )
