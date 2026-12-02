"""Django-backed menu persistence and tenant-scoped lookup adapter."""

from django.db import transaction

from products.models import Menu, MenuItem


class DjangoMenuWriteRepository:
    """Encapsulate tenant-scoped menu and menu-item persistence/lookups."""

    @transaction.atomic
    def create_menu_with_items(self, *, business_id, menu_data, items_data):
        menu = Menu.objects.create(business_id=business_id, **menu_data)
        items = [
            MenuItem(
                business_id=business_id,
                menu=menu,
                name=item["name"],
                description=item.get("description"),
                price=item["price"],
                image_url=item.get("image_url"),
                is_available=item.get("is_available", True),
                product_id=item.get("product_id"),
                recipe_id=item.get("recipe_id"),
            )
            for item in items_data
        ]
        if items:
            MenuItem.objects.bulk_create(items)
        return menu.pk

    def get_menu_for_business(self, business_id, menu_id):
        return Menu.objects.filter(
            business_id=business_id,
            pk=menu_id,
        ).first()

    def get_menu_item_for_business(self, business_id, item_id):
        return (
            MenuItem.objects.select_related("product")
            .filter(business_id=business_id, pk=item_id)
            .first()
        )

    def get_menu_item_for_menu_business(self, business_id, item_id):
        return MenuItem.objects.filter(
            menu__business_id=business_id,
            pk=item_id,
        ).first()

    def get_menu_with_items_for_business(self, business_id, menu_id):
        return (
            Menu.objects.filter(business_id=business_id, pk=menu_id)
            .prefetch_related("items__product")
            .get()
        )
