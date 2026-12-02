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

    def menu_exists_for_business(self, *, business_id, menu_id):
        """Lock and verify the parent menu without exposing its ORM model."""
        return (
            Menu.objects.select_for_update()
            .filter(business_id=business_id, pk=menu_id)
            .values_list("pk", flat=True)
            .first()
            is not None
        )

    def create_menu_item(self, *, business_id, menu_id, item_data):
        """Persist a menu item only when its parent menu belongs to the tenant."""
        if not Menu.objects.filter(
            business_id=business_id,
            pk=menu_id,
        ).exists():
            return None
        item = MenuItem.objects.create(
            business_id=business_id,
            menu_id=menu_id,
            name=item_data["name"],
            description=item_data.get("description"),
            price=item_data["price"],
            image_url=item_data.get("image_url"),
            is_available=item_data.get("is_available", True),
            product_id=item_data.get("product_id"),
            recipe_id=item_data.get("recipe_id"),
        )
        return item.pk

    @transaction.atomic
    def update_menu_item(self, *, business_id, item_id, item_data):
        """Apply a partial update only to an item owned by the tenant."""
        item = (
            MenuItem.objects.select_for_update()
            .filter(business_id=business_id, pk=item_id)
            .first()
        )
        if item is None:
            return None

        changed_fields = []
        for field in ("name", "description", "price", "image_url", "is_available"):
            if field in item_data:
                setattr(item, field, item_data[field])
                changed_fields.append(field)

        if "recipe_id" in item_data:
            item.recipe_id = item_data["recipe_id"]
            changed_fields.append("recipe")

        if "product_id" in item_data:
            item.product_id = item_data["product_id"]
            changed_fields.append("product")

        if changed_fields:
            item.save(update_fields=changed_fields + ["updated_at"])
        return item.pk

    def delete_menu_item(self, *, business_id, item_id):
        """Delete only an item owned by the supplied business."""
        item = (
            MenuItem.objects.select_for_update()
            .filter(
                business_id=business_id,
                menu__business_id=business_id,
                pk=item_id,
            )
            .first()
        )
        if item is None:
            return False
        item.delete()
        return True

    @transaction.atomic
    def update_menu(self, *, business_id, menu_id, menu_data, items_data):
        """Atomically update a tenant-owned menu and optionally synchronize its items."""
        menu = (
            Menu.objects.select_for_update()
            .filter(business_id=business_id, pk=menu_id)
            .first()
        )
        if menu is None:
            return None

        existing_items = None
        if items_data is not None:
            existing_items = {
                item.pk: item
                for item in MenuItem.objects.select_for_update().filter(
                    business_id=business_id,
                    menu_id=menu_id,
                )
            }
            requested_ids = {
                item_data["id"]
                for item_data in items_data
                if "id" in item_data
            }
            if not requested_ids.issubset(existing_items):
                return None

        changed_menu_fields = []
        for field in ("name", "category", "description", "sort_order", "is_active"):
            if field in menu_data:
                setattr(menu, field, menu_data[field])
                changed_menu_fields.append(field)
        if changed_menu_fields:
            menu.save(update_fields=changed_menu_fields + ["updated_at"])

        if items_data is None:
            return menu.pk

        incoming_ids = set()
        for item_data in items_data:
            item_id = item_data.get("id")
            if item_id is not None:
                item = existing_items[item_id]
            else:
                item = MenuItem(
                    business_id=business_id,
                    menu_id=menu_id,
                )

            changed_fields = []
            for field in ("name", "description", "price", "image_url", "is_available"):
                if field in item_data:
                    setattr(item, field, item_data[field])
                    changed_fields.append(field)
            if "recipe_id" in item_data:
                item.recipe_id = item_data["recipe_id"]
                changed_fields.append("recipe")
            if "product_id" in item_data:
                item.product_id = item_data["product_id"]
                changed_fields.append("product")

            if item_id is None:
                item.save()
            elif changed_fields:
                item.save(update_fields=changed_fields + ["updated_at"])
            incoming_ids.add(item.pk)

        MenuItem.objects.filter(
            business_id=business_id,
            menu_id=menu_id,
        ).exclude(pk__in=incoming_ids).delete()
        return menu.pk
