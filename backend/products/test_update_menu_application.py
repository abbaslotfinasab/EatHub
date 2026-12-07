from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, call, patch

from django.test import SimpleTestCase, TestCase

from accounts.models import Business
from products.application.update_menu import (
    MenuUpdateProductUnavailable,
    MenuUpdateRecipeUnavailable,
    UpdateMenu,
)
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.models import Menu, MenuItem


class UpdateMenuUseCaseTests(SimpleTestCase):
    def setUp(self):
        self.repository = Mock()
        self.repository.update_menu.return_value = 31
        self.resolve_products = Mock()
        self.validate_recipe = Mock()
        self.use_case = UpdateMenu(
            self.repository,
            resolve_products=self.resolve_products,
            validate_recipe=self.validate_recipe,
        )

    def test_validates_all_nested_references_and_uses_scalar_repository_contract(self):
        data = {
            "name": "Dinner",
            "items": [
                {"id": 11, "name": "Burger", "product_id": 7, "recipe_id": 9},
                {"name": "Fries", "price": "5.00", "product_id": 8, "recipe_id": 10},
            ],
        }

        result = self.use_case.execute(
            business_id=3,
            menu_id=31,
            validated_data=data,
        )

        self.assertEqual(result, 31)
        self.resolve_products.assert_called_once_with(3, {7, 8})
        self.validate_recipe.assert_has_calls([call(3, 9), call(3, 10)], any_order=True)
        self.repository.update_menu.assert_called_once_with(
            business_id=3,
            menu_id=31,
            menu_data={"name": "Dinner"},
            items_data=data["items"],
        )
        self.assertIn("items", data)

    def test_omitted_items_are_not_validated_and_are_passed_as_none(self):
        self.use_case.execute(
            business_id=3,
            menu_id=31,
            validated_data={"name": "Renamed"},
        )

        self.resolve_products.assert_not_called()
        self.validate_recipe.assert_not_called()
        self.repository.update_menu.assert_called_once_with(
            business_id=3,
            menu_id=31,
            menu_data={"name": "Renamed"},
            items_data=None,
        )

    def test_empty_items_are_passed_as_explicit_empty_collection(self):
        self.use_case.execute(
            business_id=3,
            menu_id=31,
            validated_data={"items": []},
        )

        self.resolve_products.assert_called_once_with(3, set())
        self.repository.update_menu.assert_called_once_with(
            business_id=3,
            menu_id=31,
            menu_data={},
            items_data=[],
        )

    def test_invalid_product_prevents_persistence(self):
        self.resolve_products.side_effect = MenuUpdateProductUnavailable

        with self.assertRaises(MenuUpdateProductUnavailable):
            self.use_case.execute(
                business_id=3,
                menu_id=31,
                validated_data={"items": [{"name": "Burger", "price": "12", "product_id": 99}]},
            )

        self.repository.update_menu.assert_not_called()

    def test_invalid_recipe_prevents_persistence(self):
        self.validate_recipe.side_effect = MenuUpdateRecipeUnavailable

        with self.assertRaises(MenuUpdateRecipeUnavailable):
            self.use_case.execute(
                business_id=3,
                menu_id=31,
                validated_data={"items": [{"name": "Burger", "price": "12", "recipe_id": 99}]},
            )

        self.repository.update_menu.assert_not_called()

    def test_application_use_case_has_no_framework_or_infrastructure_dependency(self):
        source = Path(__file__).parent.joinpath("application", "update_menu.py").read_text(encoding="utf-8")
        for forbidden in (
            "django",
            "rest_framework",
            "accounts.models",
            "products.infrastructure",
            "products.services.menu_service",
        ):
            self.assertNotIn(forbidden, source)


class DjangoMenuAggregateUpdateRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Update Menu Business")
        self.other_business = Business.objects.create(name="Other Update Menu Business")
        self.menu = Menu.objects.create(
            business=self.business,
            name="Lunch",
            category="Food",
        )
        self.other_menu = Menu.objects.create(
            business=self.other_business,
            name="Foreign Lunch",
            category="Food",
        )
        self.item = MenuItem.objects.create(
            business=self.business,
            menu=self.menu,
            name="Burger",
            price=Decimal("12.00"),
        )
        self.second_item = MenuItem.objects.create(
            business=self.business,
            menu=self.menu,
            name="Fries",
            price=Decimal("5.00"),
        )
        self.foreign_item = MenuItem.objects.create(
            business=self.other_business,
            menu=self.other_menu,
            name="Foreign Burger",
            price=Decimal("13.00"),
        )
        self.repository = DjangoMenuWriteRepository()

    def test_updates_menu_and_synchronizes_existing_new_and_removed_items(self):
        menu_id = self.repository.update_menu(
            business_id=self.business.pk,
            menu_id=self.menu.pk,
            menu_data={"name": "Dinner", "is_active": False},
            items_data=[
                {"id": self.item.pk, "name": "Double Burger", "price": Decimal("15.00")},
                {"name": "Salad", "price": Decimal("8.00")},
            ],
        )

        self.assertEqual(menu_id, self.menu.pk)
        self.menu.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.menu.name, "Dinner")
        self.assertFalse(self.menu.is_active)
        self.assertEqual(self.item.name, "Double Burger")
        self.assertFalse(MenuItem.objects.filter(pk=self.second_item.pk).exists())
        self.assertTrue(
            MenuItem.objects.filter(
                business=self.business,
                menu=self.menu,
                name="Salad",
            ).exists()
        )

    def test_omitted_items_leave_existing_items_untouched(self):
        self.repository.update_menu(
            business_id=self.business.pk,
            menu_id=self.menu.pk,
            menu_data={"name": "Brunch"},
            items_data=None,
        )

        self.assertTrue(MenuItem.objects.filter(pk=self.item.pk).exists())
        self.assertTrue(MenuItem.objects.filter(pk=self.second_item.pk).exists())

    def test_empty_items_delete_all_items_for_the_menu(self):
        self.repository.update_menu(
            business_id=self.business.pk,
            menu_id=self.menu.pk,
            menu_data={},
            items_data=[],
        )

        self.assertFalse(MenuItem.objects.filter(menu=self.menu).exists())

    def test_foreign_item_id_rejects_entire_update_without_cross_tenant_mutation(self):
        result = self.repository.update_menu(
            business_id=self.business.pk,
            menu_id=self.menu.pk,
            menu_data={"name": "Must Not Persist"},
            items_data=[{"id": self.foreign_item.pk, "name": "Unauthorized"}],
        )

        self.assertIsNone(result)
        self.menu.refresh_from_db()
        self.foreign_item.refresh_from_db()
        self.assertEqual(self.menu.name, "Lunch")
        self.assertEqual(self.foreign_item.name, "Foreign Burger")

    def test_foreign_menu_is_not_updated(self):
        result = self.repository.update_menu(
            business_id=self.business.pk,
            menu_id=self.other_menu.pk,
            menu_data={"name": "Unauthorized"},
            items_data=None,
        )

        self.assertIsNone(result)
        self.other_menu.refresh_from_db()
        self.assertEqual(self.other_menu.name, "Foreign Lunch")

    def test_bootstrap_update_rolls_back_aggregate_when_repository_fails_after_write(self):
        from products.bootstrap import update_menu

        original_update = DjangoMenuWriteRepository.update_menu

        def update_then_fail(repository, **kwargs):
            original_update(repository, **kwargs)
            raise RuntimeError("simulated failure after persistence")

        with patch.object(DjangoMenuWriteRepository, "update_menu", update_then_fail):
            with self.assertRaisesRegex(RuntimeError, "simulated failure"):
                update_menu(
                    business_id=self.business.pk,
                    menu_id=self.menu.pk,
                    validated_data={
                        "name": "Must Roll Back",
                        "items": [{"id": self.item.pk, "name": "Must Also Roll Back"}],
                    },
                )

        self.menu.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.menu.name, "Lunch")
        self.assertEqual(self.item.name, "Burger")


class UpdateMenuPresentationArchitectureTests(SimpleTestCase):
    def test_patch_view_uses_application_composition_and_keeps_frameworks_out_of_use_case(self):
        presentation = Path(__file__).parent.joinpath(
            "presentation", "menu_update_views.py"
        ).read_text(encoding="utf-8")
        bootstrap = Path(__file__).parent.joinpath("bootstrap.py").read_text(encoding="utf-8")
        application = Path(__file__).parent.joinpath(
            "application", "update_menu.py"
        ).read_text(encoding="utf-8")

        self.assertIn("from products.bootstrap import", presentation)
        self.assertIn("update_menu(", presentation)
        self.assertNotIn("MenuService", presentation)
        self.assertNotIn("products.infrastructure", presentation)
        self.assertIn("UpdateMenu(", bootstrap)
        for forbidden in ("django", "rest_framework", "products.infrastructure", "products.services"):
            self.assertNotIn(forbidden, application)
