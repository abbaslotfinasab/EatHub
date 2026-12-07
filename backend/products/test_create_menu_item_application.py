from unittest.mock import Mock
from pathlib import Path

from django.test import SimpleTestCase, TestCase

from accounts.models import Business
from products.application.create_menu import (
    MenuProductUnavailable,
    MenuRecipeUnavailable,
)
from products.application.create_menu_item import CreateMenuItem
from products.infrastructure.django.menu_write_repository import (
    DjangoMenuWriteRepository,
)
from products.models import Menu, MenuItem


class CreateMenuItemUseCaseTests(SimpleTestCase):
    def setUp(self):
        self.repository = Mock()
        self.repository.menu_exists_for_business.return_value = True
        self.repository.create_menu_item.return_value = 81
        self.resolve_products = Mock()
        self.validate_recipe = Mock()
        self.use_case = CreateMenuItem(
            self.repository,
            resolve_products=self.resolve_products,
            validate_recipe=self.validate_recipe,
        )

    def test_validates_references_and_persists_scalar_contract(self):
        data = {
            "name": "Burger",
            "price": "12.00",
            "product_id": 7,
            "recipe_id": 9,
        }

        result = self.use_case.execute(
            business_id=3,
            menu_id=5,
            validated_data=data,
        )

        self.assertEqual(result, 81)
        self.repository.menu_exists_for_business.assert_called_once_with(
            business_id=3,
            menu_id=5,
        )
        self.resolve_products.assert_called_once_with(3, {7})
        self.validate_recipe.assert_called_once_with(3, 9)
        self.repository.create_menu_item.assert_called_once_with(
            business_id=3,
            menu_id=5,
            item_data=data,
        )
        self.assertEqual(data["name"], "Burger")

    def test_missing_or_foreign_menu_returns_none_before_validation(self):
        self.repository.menu_exists_for_business.return_value = False

        result = self.use_case.execute(
            business_id=3,
            menu_id=99,
            validated_data={"name": "Burger", "price": "12.00"},
        )

        self.assertIsNone(result)
        self.resolve_products.assert_not_called()
        self.validate_recipe.assert_not_called()
        self.repository.create_menu_item.assert_not_called()

    def test_invalid_product_prevents_persistence(self):
        self.resolve_products.side_effect = MenuProductUnavailable

        with self.assertRaises(MenuProductUnavailable):
            self.use_case.execute(
                business_id=3,
                menu_id=5,
                validated_data={"name": "Burger", "price": "12", "product_id": 7},
            )

        self.repository.create_menu_item.assert_not_called()

    def test_invalid_recipe_prevents_persistence(self):
        self.validate_recipe.side_effect = MenuRecipeUnavailable

        with self.assertRaises(MenuRecipeUnavailable):
            self.use_case.execute(
                business_id=3,
                menu_id=5,
                validated_data={"name": "Burger", "price": "12", "recipe_id": 9},
            )

        self.repository.create_menu_item.assert_not_called()

    def test_application_use_case_has_no_framework_or_infrastructure_dependency(self):
        source = Path(__file__).parent.joinpath(
            "application", "create_menu_item.py"
        ).read_text(encoding="utf-8")
        for forbidden in (
            "django",
            "rest_framework",
            "accounts.models",
            "products.infrastructure",
            "products.services.menu_service",
        ):
            self.assertNotIn(forbidden, source)


class DjangoMenuItemWriteRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Menu Item Business")
        self.other_business = Business.objects.create(name="Other Menu Item Business")
        self.menu = Menu.objects.create(
            business=self.business,
            name="Lunch",
            category="Food",
        )
        self.foreign_menu = Menu.objects.create(
            business=self.other_business,
            name="Foreign Lunch",
            category="Food",
        )
        self.repository = DjangoMenuWriteRepository()

    def test_menu_existence_check_is_tenant_scoped(self):
        self.assertTrue(
            self.repository.menu_exists_for_business(
                business_id=self.business.pk,
                menu_id=self.menu.pk,
            )
        )
        self.assertFalse(
            self.repository.menu_exists_for_business(
                business_id=self.business.pk,
                menu_id=self.foreign_menu.pk,
            )
        )

    def test_creates_menu_item_with_scalar_tenant_and_foreign_keys(self):
        item_id = self.repository.create_menu_item(
            business_id=self.business.pk,
            menu_id=self.menu.pk,
            item_data={
                "name": "Burger",
                "price": "12.00",
                "product_id": None,
                "recipe_id": None,
            },
        )

        item = MenuItem.objects.get(
            pk=item_id,
            business_id=self.business.pk,
            menu_id=self.menu.pk,
        )
        self.assertEqual(item.name, "Burger")

    def test_repository_refuses_foreign_tenant_menu(self):
        item_id = self.repository.create_menu_item(
            business_id=self.business.pk,
            menu_id=self.foreign_menu.pk,
            item_data={"name": "Intruder", "price": "1.00"},
        )

        self.assertIsNone(item_id)
        self.assertFalse(
            MenuItem.objects.filter(
                business_id=self.business.pk,
                menu_id=self.foreign_menu.pk,
            ).exists()
        )
