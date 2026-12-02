from collections.abc import Callable

from products.application.ports.menu_update_repository import MenuUpdateRepository


class MenuUpdateProductUnavailable(Exception):
    """One or more requested products are inactive or outside the business."""


class MenuUpdateRecipeUnavailable(Exception):
    """A requested recipe is not available inside the business."""


class UpdateMenu:
    """Update a menu aggregate after validating its business-scoped references."""

    def __init__(
        self,
        repository: MenuUpdateRepository,
        *,
        resolve_products: Callable[[int, set[int]], None],
        validate_recipe: Callable[[int, int], None],
    ):
        self._repository = repository
        self._resolve_products = resolve_products
        self._validate_recipe = validate_recipe

    def execute(
        self, *, business_id: int, menu_id: int, validated_data: dict
    ) -> int | None:
        values = dict(validated_data)
        items_data = values.pop("items", None)

        if items_data is not None:
            product_ids = {
                item["product_id"]
                for item in items_data
                if item.get("product_id") is not None
            }
            self._resolve_products(business_id, product_ids)

            recipe_ids = {
                item["recipe_id"]
                for item in items_data
                if item.get("recipe_id") is not None
            }
            for recipe_id in recipe_ids:
                self._validate_recipe(business_id, recipe_id)

        return self._repository.update_menu(
            business_id=business_id,
            menu_id=menu_id,
            menu_data=values,
            items_data=items_data,
        )
