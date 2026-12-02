from unittest.mock import Mock

from django.test import SimpleTestCase, TestCase

from accounts.models import Business
from products.application.create_menu import (
    CreateMenu,
    MenuProductUnavailable,
    MenuRecipeUnavailable,
)
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.models import Menu, MenuItem


class CreateMenuUseCaseTests(SimpleTestCase):
    def setUp(self):
        self.repository = Mock()
        self.repository.create_menu_with_items.return_value = 42
        self.resolve_products = Mock()
        self.validate_recipe = Mock()
        self.use_case = CreateMenu(
            self.repository,
            resolve_products=self.resolve_products,
            validate_recipe=self.validate_recipe,
        )

    def test_validates_external_references_and_persists_scalar_contract(self):
        data = {
            "name": "Lunch",
            "category": "Food",
            "items": [
                {"name": "Burger", "price": "12.00", "product_id": 7, "recipe_id": 9},
                {"name": "Fries", "price": "5.00", "product_id": 7},
            ],
        }

        result = self.use_case.execute(business_id=3, validated_data=data)

        self.assertEqual(result, 42)
        self.resolve_products.assert_called_once_with(3, {7})
        self.validate_recipe.assert_called_once_with(3, 9)
        self.repository.create_menu_with_items.assert_called_once_with(
            business_id=3,
            menu_data={"name": "Lunch", "category": "Food"},
            items_data=data["items"],
        )
        self.assertIn("items", data)

    def test_rejects_invalid_product_before_persistence(self):
        self.resolve_products.side_effect = MenuProductUnavailable
        with self.assertRaises(MenuProductUnavailable):
            self.use_case.execute(
                business_id=3,
                validated_data={"name": "Lunch", "items": [{"name": "Burger", "price": "12", "product_id": 7}]},
            )
        self.repository.create_menu_with_items.assert_not_called()

    def test_rejects_invalid_recipe_before_persistence(self):
        self.validate_recipe.side_effect = MenuRecipeUnavailable
        with self.assertRaises(MenuRecipeUnavailable):
            self.use_case.execute(
                business_id=3,
                validated_data={"name": "Lunch", "items": [{"name": "Burger", "price": "12", "recipe_id": 9}]},
            )
        self.repository.create_menu_with_items.assert_not_called()

    def test_application_use_case_has_no_framework_or_orm_dependency(self):
        from pathlib import Path
        source = Path(__file__).parent.joinpath("application", "create_menu.py").read_text(encoding="utf-8")
        for forbidden in ("django", "rest_framework", "accounts.models", "products.services.menu_service"):
            self.assertNotIn(forbidden, source)


class DjangoMenuWriteRepositoryCreateTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Create Menu Business")
        self.other_business = Business.objects.create(name="Other Create Menu Business")
        self.repository = DjangoMenuWriteRepository()

    def test_creates_menu_and_items_using_scalar_business_and_foreign_keys(self):
        menu_id = self.repository.create_menu_with_items(
            business_id=self.business.pk,
            menu_data={"name": "Lunch", "category": "Food"},
            items_data=[
                {"name": "Burger", "price": "12.00", "product_id": None, "recipe_id": None},
            ],
        )
        menu = Menu.objects.get(pk=menu_id, business_id=self.business.pk)
        item = MenuItem.objects.get(menu=menu, business_id=self.business.pk)
        self.assertEqual(item.name, "Burger")

    def test_create_repository_never_uses_another_business_id(self):
        menu_id = self.repository.create_menu_with_items(
            business_id=self.business.pk,
            menu_data={"name": "Lunch", "category": "Food"},
            items_data=[],
        )
        self.assertTrue(Menu.objects.filter(pk=menu_id, business=self.business).exists())
        self.assertFalse(Menu.objects.filter(pk=menu_id, business=self.other_business).exists())


    def test_menu_create_presentation_uses_composition_boundary(self):
        from pathlib import Path
        source = Path(__file__).parent.joinpath("presentation", "menu_create_views.py").read_text(encoding="utf-8")
        self.assertIn("from products.bootstrap import", source)
        self.assertNotIn("products.infrastructure", source)
