from accounts.models import Business
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.services.menu_service import MenuService


class UpdateMenuItem:
    """Update a menu item using a server-resolved business identifier."""

    def execute(self, *, business_id, item_id, validated_data):
        Business.objects.get(pk=business_id)
        item = DjangoMenuWriteRepository().get_menu_item_for_business(
            business_id, item_id,
        )
        if item is None:
            return None
        return MenuService.update_item(item, validated_data)
