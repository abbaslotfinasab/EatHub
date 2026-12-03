from pathlib import Path
from unittest.mock import Mock

from django.test import SimpleTestCase

from products.application.get_menu import GetMenu
from products.application.get_public_restaurant_menu import GetPublicRestaurantMenu
from products.application.list_menus import ListMenus


class MenuReadUseCaseTests(SimpleTestCase):
    def setUp(self):
        self.repository = Mock()

    def test_list_menus_passes_only_business_id_to_repository(self):
        expected = [object(), object()]
        self.repository.list_for_business.return_value = expected

        result = ListMenus(self.repository).execute(business_id=41)

        self.assertIs(result, expected)
        self.repository.list_for_business.assert_called_once_with(41)

    def test_get_menu_is_business_scoped(self):
        expected = object()
        self.repository.get_for_business.return_value = expected

        result = GetMenu(self.repository).execute(business_id=41, menu_id=7)

        self.assertIs(result, expected)
        self.repository.get_for_business.assert_called_once_with(41, 7)

    def test_get_menu_preserves_not_found_result(self):
        self.repository.get_for_business.return_value = None

        result = GetMenu(self.repository).execute(business_id=41, menu_id=999)

        self.assertIsNone(result)

    def test_public_menu_resolves_by_slug_without_trusting_client_tenant_id(self):
        expected = object()
        self.repository.get_public_restaurant_menu.return_value = expected

        result = GetPublicRestaurantMenu(self.repository).execute(slug="sample-cafe")

        self.assertIs(result, expected)
        self.repository.get_public_restaurant_menu.assert_called_once_with("sample-cafe")


class MenuReadArchitectureTests(SimpleTestCase):
    def test_application_read_contracts_do_not_depend_on_framework_or_infrastructure(self):
        root = Path(__file__).parent / "application"
        files = [
            root / "menu_read_models.py",
            root / "ports" / "menu_read_repository.py",
            root / "list_menus.py",
            root / "get_menu.py",
            root / "get_public_restaurant_menu.py",
        ]
        for path in files:
            source = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertNotRegex(
                    source,
                    r"(^|\n)\s*(from|import) (django|rest_framework|products\.infrastructure)",
                )

    def test_menu_presentation_reads_only_through_bootstrap(self):
        root = Path(__file__).parent / "presentation"
        files = [
            root / "menu_read_views.py",
            root / "public_menu_read_views.py",
        ]
        for path in files:
            source = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertIn("products.bootstrap", source)
                self.assertNotIn("products.infrastructure", source)


    def test_menu_serializers_do_not_import_orm_models_or_use_model_serializer(self):
        source = (Path(__file__).parent / "serializers" / "menu_serializer.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("products.models", source)
        self.assertNotIn("ModelSerializer", source)

    def test_public_menu_route_uses_presentation_view(self):
        source = (Path(__file__).parent / "urls.py").read_text(encoding="utf-8")
        self.assertIn("products.presentation.public_menu_read_views", source)
        self.assertIn("PublicRestaurantMenuAPIView.as_view()", source)
