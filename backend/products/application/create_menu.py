from collections.abc import Callable

from products.application.ports.menu_write_repository import MenuWriteRepository


class MenuProductUnavailable(Exception):
    """One or more requested products are inactive or outside the business."""


class MenuRecipeUnavailable(Exception):
    """A requested recipe is not available inside the business."""


class CreateMenu:
    """Create a menu after validating its external business-scoped references."""

    def __init__(
        self,
        repository: MenuWriteRepository,
        *,
        resolve_products: Callable[[int, set[int]], None],
        validate_recipe: Callable[[int, int], None],
    ):
        self._repository = repository
        self._resolve_products = resolve_products
        self._validate_recipe = validate_recipe

    def execute(self, *, business_id: int, validated_data: dict) -> int:
        values = dict(validated_data)
        items_data = list(values.pop("items", []))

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

        return self._repository.create_menu_with_items(
            business_id=business_id,
            menu_data=values,
            items_data=items_data,
        )
