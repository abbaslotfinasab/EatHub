from accounts.models import Business
from products.services.menu_service import MenuService


class CreateMenu:
    """Resolve the authorized business at the application boundary."""

    def execute(self, *, business_id, validated_data):
        business = Business.objects.get(pk=business_id)
        return MenuService.create_menu_with_items(
            business=business,
            validated_data=validated_data,
        )
