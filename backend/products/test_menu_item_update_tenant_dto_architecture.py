from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.menu_item_update_views import MenuItemUpdateAPIView


class MenuItemUpdateTenantDtoArchitectureTests(SimpleTestCase):
    def test_menu_item_update_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(MenuItemUpdateAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_menu_item_update_presentation_uses_only_scalar_tenant_context(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "menu_item_update_views.py"
        ).read_text(encoding="utf-8")
        self.assertIn("request.business_id", source)
        self.assertNotRegex(
            source,
            r"request\\.(business|membership|role)\\b",
        )
        self.assertNotIn('"business": request.business', source)

    def test_menu_item_update_route_uses_dto_view(self):
        source = Path(__file__).parent.joinpath("urls.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("DtoMenuItemUpdateAPIView.as_view()", source)
