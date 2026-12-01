from accounts.models import Business
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.services.menu_service import MenuService


class CreateMenuItem:
    """Create a menu item using a server-resolved business identifier."""

    def execute(self, *, business_id, menu_id, validated_data):
        business = Business.objects.get(pk=business_id)
        menu = DjangoMenuWriteRepository().get_menu_for_business(
            business_id, menu_id,
        )
        if menu is None:
            return None
        return MenuService.create_item(
            business=business,
            menu=menu,
            data=validated_data,
        )
