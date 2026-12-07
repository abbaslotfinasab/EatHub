from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.menu_create_views import MenuCreateAPIView as DtoMenuCreateAPIView
from products.presentation.menu_read_views import (
    MenuDetailAPIView,
    MenuListAPIView,
)
from products.presentation.menu_update_views import MenuUpdateAPIView
from products.presentation.menu_delete_views import MenuDeleteAPIView
from products.presentation.menu_item_delete_views import MenuItemDeleteAPIView


class MenuReadTenantDtoArchitectureTests(SimpleTestCase):
    def test_menu_read_views_use_application_tenant_base(self):
        for view in (MenuListAPIView, MenuDetailAPIView):
            with self.subTest(view=view.__name__):
                self.assertTrue(issubclass(view, ExplicitApplicationTenantAPIView))

    def test_menu_read_presentation_has_no_legacy_tenant_model_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "menu_read_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")



class MenuUpdateTenantDtoArchitectureTests(SimpleTestCase):
    def test_menu_update_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(MenuUpdateAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_menu_update_presentation_uses_only_scalar_tenant_context(self):
        menu_update_source = Path(__file__).parent.joinpath(
            "presentation", "menu_update_views.py"
        ).read_text(encoding="utf-8")

        self.assertIn("request.business_id", menu_update_source)
        self.assertNotRegex(
            menu_update_source,
            r"request\.(business|membership|role)\b",
        )
        self.assertNotIn('"business": request.business', menu_update_source)


class MenuDeleteTenantDtoArchitectureTests(SimpleTestCase):
    def test_menu_delete_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(MenuDeleteAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_menu_delete_presentation_uses_only_scalar_tenant_context(self):
        menu_delete_source = Path(__file__).parent.joinpath(
            "presentation", "menu_delete_views.py"
        ).read_text(encoding="utf-8")

        self.assertIn("request.business_id", menu_delete_source)
        self.assertNotRegex(
            menu_delete_source,
            r"request\.(business|membership|role)\b",
        )

    def test_menu_delete_route_uses_dto_view(self):
        source = Path(__file__).parent.joinpath("urls.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("DtoMenuDeleteAPIView.as_view()", source)


class MenuItemDeleteTenantDtoArchitectureTests(SimpleTestCase):
    def test_menu_item_delete_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(MenuItemDeleteAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_menu_item_delete_uses_only_scalar_tenant_context(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "menu_item_delete_views.py"
        ).read_text(encoding="utf-8")

        self.assertIn("request.business_id", source)
        self.assertNotRegex(
            source,
            r"request\.(business|membership|role)\b",
        )

    def test_menu_item_delete_route_uses_dto_view(self):
        source = Path(__file__).parent.joinpath("urls.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("DtoMenuItemDeleteAPIView.as_view()", source)



class MenuCreateTenantDtoArchitectureTests(SimpleTestCase):
    def test_menu_create_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(DtoMenuCreateAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_menu_create_presentation_uses_only_scalar_tenant_context(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "menu_create_views.py"
        ).read_text(encoding="utf-8")
        self.assertIn("request.business_id", source)
        self.assertNotRegex(
            source,
            r"request\.(business|membership|role)\b",
        )

    def test_menu_create_route_uses_dto_view(self):
        source = Path(__file__).parent.joinpath("urls.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("DtoMenuCreateAPIView.as_view()", source)
