from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.menu_read_views import (
    MenuDetailAPIView,
    MenuListAPIView,
)
from products.views import MenuUpdateAPIView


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
        source = Path(__file__).parent.joinpath("views.py").read_text(
            encoding="utf-8"
        )
        start = source.index("class MenuUpdateAPIView(")
        end = source.index("\nclass MenuDeleteAPIView(", start)
        menu_update_source = source[start:end]

        self.assertIn("request.business_id", menu_update_source)
        self.assertNotRegex(
            menu_update_source,
            r"request\.(business|membership|role)\b",
        )
        self.assertNotIn('"business": request.business', menu_update_source)


class MenuDeleteTenantDtoArchitectureTests(SimpleTestCase):
    def test_menu_delete_uses_application_tenant_base(self):
        from products.views import MenuDeleteAPIView

        self.assertTrue(
            issubclass(MenuDeleteAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_menu_delete_presentation_uses_only_scalar_tenant_context(self):
        source = Path(__file__).parent.joinpath("views.py").read_text(
            encoding="utf-8"
        )
        start = source.index("class MenuDeleteAPIView(")
        end = source.index("\n\nclass PublicRestaurantMenuAPIView(", start)
        menu_delete_source = source[start:end]

        self.assertIn("request.business_id", menu_delete_source)
        self.assertNotRegex(
            menu_delete_source,
            r"request\.(business|membership|role)\b",
        )


class MenuItemDeleteTenantDtoArchitectureTests(SimpleTestCase):
    def test_menu_item_delete_uses_application_tenant_base(self):
        from products.views import MenuItemDeleteAPIView

        self.assertTrue(
            issubclass(MenuItemDeleteAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_menu_item_delete_uses_only_scalar_tenant_context(self):
        source = Path(__file__).parent.joinpath("views.py").read_text(
            encoding="utf-8"
        )
        start = source.index("class MenuItemDeleteAPIView(")
        end = source.index("\nclass OrderCreateAPIView(", start)
        menu_item_delete_source = source[start:end]

        self.assertIn("request.business_id", menu_item_delete_source)
        self.assertNotRegex(
            menu_item_delete_source,
            r"request\.(business|membership|role)\b",
        )
