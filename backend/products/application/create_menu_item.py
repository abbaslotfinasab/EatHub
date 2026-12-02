from collections.abc import Callable

from products.application.ports.menu_item_write_repository import (
    MenuItemWriteRepository,
)


class CreateMenuItem:
    """Create one menu item using scalar tenant and foreign-key identifiers."""

    def __init__(
        self,
        repository: MenuItemWriteRepository,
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
        if not self._repository.menu_exists_for_business(
            business_id=business_id,
            menu_id=menu_id,
        ):
            return None

        item_data = dict(validated_data)
        product_id = item_data.get("product_id")
        product_ids = {product_id} if product_id is not None else set()
        self._resolve_products(business_id, product_ids)

        recipe_id = item_data.get("recipe_id")
        if recipe_id is not None:
            self._validate_recipe(business_id, recipe_id)

        return self._repository.create_menu_item(
            business_id=business_id,
            menu_id=menu_id,
            item_data=item_data,
        )
