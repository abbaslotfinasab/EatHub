from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.menu_read_views import (
    MenuDetailAPIView,
    MenuListAPIView,
)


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
