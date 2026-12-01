import re
from pathlib import Path

from django.test import SimpleTestCase


class BusinessInventorySettingsTenantDTOArchitectureTests(SimpleTestCase):
    def test_inventory_settings_view_does_not_read_orm_business_from_request_context(self):
        source = Path("accounts/views.py").read_text()
        view_source = source.split(
            "class BusinessInventorySettingsAPIView", 1
        )[1]

        self.assertNotIn("request.tenant_context.business", view_source)
        self.assertIn("get_business_inventory_settings().execute(", view_source)
        self.assertIn("business_id=request.business_id", view_source)

    def test_inventory_settings_repository_exposes_scalar_read_contract(self):
        source = Path(
            "accounts/infrastructure/django/business_inventory_settings_repository.py"
        ).read_text()
        compact_source = re.sub(r"\\s+", "", source)

        self.assertIn("defget_inventory_enabled(self,*,business_id:int)", compact_source)
        self.assertIn(
            'values_list("inventory_enabled",flat=True)',
            compact_source,
        )
