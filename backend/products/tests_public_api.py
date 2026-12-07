from decimal import Decimal

from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Business
from products.models import Menu, MenuItem


class PublicRestaurantAndMenuAPITests(APITestCase):
    def setUp(self):
        self.restaurant = Business.objects.create(
            name="Public Noodle House",
            slug="public-noodle-house",
            description="Fresh noodles",
            address="12 Main Street",
            number="+10000000000",
            is_active=True,
        )
        self.other_restaurant = Business.objects.create(
            name="Other Restaurant",
            slug="other-restaurant",
            is_active=True,
        )
        self.inactive_restaurant = Business.objects.create(
            name="Hidden Restaurant",
            slug="hidden-restaurant",
            is_active=False,
        )

        self.menu = Menu.objects.create(
            business=self.restaurant,
            name="Lunch",
            category="Main",
            description="Lunch menu",
            is_active=True,
        )
        self.hidden_menu = Menu.objects.create(
            business=self.restaurant,
            name="Staff Menu",
            category="Internal",
            is_active=False,
        )
        self.other_menu = Menu.objects.create(
            business=self.other_restaurant,
            name="Other Menu",
            category="Main",
            is_active=True,
        )

        self.noodles = MenuItem.objects.create(
            business=self.restaurant,
            menu=self.menu,
            name="Spicy Noodles",
            description="Chili and sesame",
            price=Decimal("12.50"),
            image_url="https://cdn.example.test/noodles.jpg",
            is_available=True,
        )
        self.unavailable = MenuItem.objects.create(
            business=self.restaurant,
            menu=self.menu,
            name="Sold Out Soup",
            price=Decimal("8.00"),
            is_available=False,
        )
        self.hidden_item = MenuItem.objects.create(
            business=self.restaurant,
            menu=self.hidden_menu,
            name="Staff Special",
            price=Decimal("2.00"),
            is_available=True,
        )
        self.other_item = MenuItem.objects.create(
            business=self.other_restaurant,
            menu=self.other_menu,
            name="Other Dish",
            price=Decimal("19.00"),
            is_available=True,
        )

    def test_discovery_is_public_searchable_and_bounded(self):
        response = self.client.get("/api/public/restaurants/", {"q": "noodle", "page_size": 1})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["page"], 1)
        self.assertEqual(response.data["page_size"], 1)
        self.assertEqual(response.data["results"][0]["slug"], self.restaurant.slug)
        self.assertEqual(
            set(response.data["results"][0].keys()),
            {"id", "name", "slug", "description", "logo", "address"},
        )

    def test_discovery_never_lists_inactive_businesses(self):
        response = self.client.get("/api/public/restaurants/")
        slugs = {item["slug"] for item in response.data["results"]}

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(self.restaurant.slug, slugs)
        self.assertNotIn(self.inactive_restaurant.slug, slugs)

    def test_public_profile_uses_allow_list_and_hides_business_phone(self):
        response = self.client.get(f"/api/public/restaurants/{self.restaurant.slug}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            set(response.data["restaurant"].keys()),
            {"id", "name", "slug", "description", "logo", "address"},
        )
        self.assertNotIn("number", response.data["restaurant"])

    def test_public_menu_search_only_returns_available_items_from_active_menus(self):
        response = self.client.get(
            f"/api/public/restaurants/{self.restaurant.slug}/menu/items/",
            {"q": "noodles", "category": "Main"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], self.noodles.pk)
        self.assertEqual(
            set(response.data["results"][0].keys()),
            {
                "id", "menu_id", "menu_name", "category", "name",
                "description", "price", "image_url", "is_available",
            },
        )
        returned_ids = {row["id"] for row in response.data["results"]}
        self.assertNotIn(self.unavailable.pk, returned_ids)
        self.assertNotIn(self.hidden_item.pk, returned_ids)
        self.assertNotIn(self.other_item.pk, returned_ids)

    def test_menu_search_paginates_with_stable_count(self):
        for index in range(3):
            MenuItem.objects.create(
                business=self.restaurant,
                menu=self.menu,
                name=f"Dish {index}",
                price=Decimal("5.00"),
                is_available=True,
            )

        response = self.client.get(
            f"/api/public/restaurants/{self.restaurant.slug}/menu/items/",
            {"page": 2, "page_size": 2},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 4)
        self.assertEqual(response.data["page"], 2)
        self.assertEqual(response.data["page_size"], 2)
        self.assertEqual(len(response.data["results"]), 2)

    def test_public_item_detail_is_scoped_to_restaurant_and_visibility(self):
        visible = self.client.get(
            f"/api/public/restaurants/{self.restaurant.slug}/menu/items/{self.noodles.pk}/"
        )
        cross_tenant = self.client.get(
            f"/api/public/restaurants/{self.restaurant.slug}/menu/items/{self.other_item.pk}/"
        )
        unavailable = self.client.get(
            f"/api/public/restaurants/{self.restaurant.slug}/menu/items/{self.unavailable.pk}/"
        )

        self.assertEqual(visible.status_code, status.HTTP_200_OK)
        self.assertEqual(visible.data["item"]["id"], self.noodles.pk)
        self.assertEqual(cross_tenant.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(unavailable.status_code, status.HTTP_404_NOT_FOUND)

    def test_unknown_query_parameters_are_rejected(self):
        response = self.client.get(
            "/api/public/restaurants/",
            {"business_id": self.restaurant.pk},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_public_menu_legacy_route_remains_compatible(self):
        response = self.client.get(
            f"/api/public/restaurants/{self.restaurant.slug}/menu/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["restaurant"]["slug"], self.restaurant.slug)
        self.assertEqual(len(response.data["menus"]), 1)
        self.assertEqual(response.data["menus"][0]["items"][0]["id"], self.noodles.pk)


    def test_legacy_public_menu_does_not_leak_item_with_mismatched_business(self):
        mismatched = MenuItem.objects.create(
            business=self.other_restaurant,
            menu=self.menu,
            name="Cross-tenant leak candidate",
            price=Decimal("99.00"),
            is_available=True,
        )

        response = self.client.get(
            f"/api/public/restaurants/{self.restaurant.slug}/menu/"
        )
        returned_ids = {
            item["id"]
            for menu in response.data["menus"]
            for item in menu["items"]
        }

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn(mismatched.pk, returned_ids)
