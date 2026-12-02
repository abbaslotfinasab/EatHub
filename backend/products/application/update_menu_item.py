from collections.abc import Callable

from products.application.create_menu import (
    MenuProductUnavailable,
    MenuRecipeUnavailable,
)
from products.application.ports.menu_item_update_repository import (
    MenuItemUpdateRepository,
)


class UpdateMenuItem:
    """Update one menu item using scalar tenant and foreign-key identifiers."""

    def __init__(
        self,
        repository: MenuItemUpdateRepository,
        *,
        resolve_products: Callable[[int, set[int]], None],
        validate_recipe: Callable[[int, int], None],
    ):
        self._repository = repository
        self._resolve_products = resolve_products
        self._validate_recipe = validate_recipe

    def execute(
        self, *, business_id: int, item_id: int, validated_data: dict
    ) -> int | None:
        item_data = dict(validated_data)

        if "product_id" in item_data:
            product_id = item_data["product_id"]
            product_ids = {product_id} if product_id is not None else set()
            self._resolve_products(business_id, product_ids)

        if "recipe_id" in item_data and item_data["recipe_id"] is not None:
            self._validate_recipe(business_id, item_data["recipe_id"])

        return self._repository.update_menu_item(
            business_id=business_id,
            item_id=item_id,
            item_data=item_data,
        )
