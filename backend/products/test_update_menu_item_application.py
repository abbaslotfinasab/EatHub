from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase

from accounts.models import Business
from products.application.update_menu_item import UpdateMenuItem
from products.infrastructure.django.menu_write_repository import (
    DjangoMenuWriteRepository,
)
from products.models import Menu, MenuItem


class UpdateMenuItemUseCaseTests(SimpleTestCase):
    def setUp(self):
        self.repository = Mock()
        self.repository.update_menu_item.return_value = 41
        self.resolve_products = Mock()
        self.validate_recipe = Mock()
        self.use_case = UpdateMenuItem(
            self.repository,
            resolve_products=self.resolve_products,
            validate_recipe=self.validate_recipe,
        )

    def test_updates_using_scalar_contract_and_does_not_mutate_input(self):
        data = {"name": "Updated meal", "product_id": 7, "recipe_id": 9}

        result = self.use_case.execute(
            business_id=3,
            item_id=41,
            validated_data=data,
        )

        self.assertEqual(result, 41)
        self.resolve_products.assert_called_once_with(3, {7})
        self.validate_recipe.assert_called_once_with(3, 9)
        self.repository.update_menu_item.assert_called_once_with(
            business_id=3,
            item_id=41,
            item_data=data,
        )
        self.assertEqual(data, {"name": "Updated meal", "product_id": 7, "recipe_id": 9})

    def test_omitted_foreign_keys_are_not_validated_or_changed(self):
        data = {"name": "Renamed"}

        self.use_case.execute(
            business_id=3,
            item_id=41,
            validated_data=data,
        )

        self.resolve_products.assert_not_called()
        self.validate_recipe.assert_not_called()
        self.repository.update_menu_item.assert_called_once_with(
            business_id=3,
            item_id=41,
            item_data={"name": "Renamed"},
        )

    def test_explicit_null_product_clears_reference_without_lookup(self):
        self.use_case.execute(
            business_id=3,
            item_id=41,
            validated_data={"product_id": None},
        )

        self.resolve_products.assert_called_once_with(3, set())
        self.validate_recipe.assert_not_called()

    def test_explicit_null_recipe_clears_reference_without_validation(self):
        self.use_case.execute(
            business_id=3,
            item_id=41,
            validated_data={"recipe_id": None},
        )

        self.validate_recipe.assert_not_called()
        self.repository.update_menu_item.assert_called_once()

    def test_invalid_product_prevents_persistence(self):
        self.resolve_products.side_effect = ValueError("invalid product")

        with self.assertRaises(ValueError):
            self.use_case.execute(
                business_id=3,
                item_id=41,
                validated_data={"product_id": 99},
            )

        self.repository.update_menu_item.assert_not_called()

    def test_invalid_recipe_prevents_persistence(self):
        self.validate_recipe.side_effect = ValueError("invalid recipe")

        with self.assertRaises(ValueError):
            self.use_case.execute(
                business_id=3,
                item_id=41,
                validated_data={"recipe_id": 99},
            )

        self.repository.update_menu_item.assert_not_called()

    def test_application_use_case_has_no_framework_or_infrastructure_dependency(self):
        source = Path(__file__).parent.joinpath(
            "application", "update_menu_item.py"
        ).read_text(encoding="utf-8")
        for forbidden in (
            "django",
            "rest_framework",
            "accounts.models",
            "products.infrastructure",
            "products.services.menu_service",
        ):
            self.assertNotIn(forbidden, source)


class DjangoMenuItemUpdateRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Update Menu Item Business")
        self.other_business = Business.objects.create(name="Other Update Business")
        self.menu = Menu.objects.create(
            business=self.business,
            name="Lunch",
            category="Food",
        )
        self.item = MenuItem.objects.create(
            business=self.business,
            menu=self.menu,
            name="Original",
            price=Decimal("10.00"),
        )
        self.repository = DjangoMenuWriteRepository()

    def test_partial_update_changes_only_submitted_fields(self):
        item_id = self.repository.update_menu_item(
            business_id=self.business.pk,
            item_id=self.item.pk,
            item_data={"name": "Changed"},
        )

        self.assertEqual(item_id, self.item.pk)
        self.item.refresh_from_db()
        self.assertEqual(self.item.name, "Changed")
        self.assertEqual(self.item.price, Decimal("10.00"))

    def test_explicit_null_foreign_keys_clear_references(self):
        item_id = self.repository.update_menu_item(
            business_id=self.business.pk,
            item_id=self.item.pk,
            item_data={"product_id": None, "recipe_id": None},
        )

        self.assertEqual(item_id, self.item.pk)
        self.item.refresh_from_db()
        self.assertIsNone(self.item.product_id)
        self.assertIsNone(self.item.recipe_id)

    def test_foreign_tenant_item_is_not_updated(self):
        foreign_menu = Menu.objects.create(
            business=self.other_business,
            name="Foreign",
            category="Food",
        )
        foreign_item = MenuItem.objects.create(
            business=self.other_business,
            menu=foreign_menu,
            name="Foreign item",
            price=Decimal("15.00"),
        )

        result = self.repository.update_menu_item(
            business_id=self.business.pk,
            item_id=foreign_item.pk,
            item_data={"name": "Unauthorized"},
        )

        self.assertIsNone(result)
        foreign_item.refresh_from_db()
        self.assertEqual(foreign_item.name, "Foreign item")


    def test_bootstrap_update_rolls_back_repository_write_when_operation_fails(self):
        from products.bootstrap import update_menu_item

        original_update = DjangoMenuWriteRepository.update_menu_item

        def update_then_fail(repository, **kwargs):
            original_update(repository, **kwargs)
            raise RuntimeError("simulated failure after persistence")

        with patch.object(
            DjangoMenuWriteRepository,
            "update_menu_item",
            update_then_fail,
        ):
            with self.assertRaisesRegex(RuntimeError, "simulated failure"):
                update_menu_item(
                    business_id=self.business.pk,
                    item_id=self.item.pk,
                    validated_data={"name": "Must roll back"},
                )

        self.item.refresh_from_db()
        self.assertEqual(self.item.name, "Original")

    def test_missing_item_returns_none(self):
        result = self.repository.update_menu_item(
            business_id=self.business.pk,
            item_id=999999,
            item_data={"name": "Missing"},
        )
        self.assertIsNone(result)
