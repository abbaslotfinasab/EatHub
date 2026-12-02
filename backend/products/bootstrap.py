from django.db import transaction

from catalog.application.exceptions import ProductsUnavailable
from catalog.bootstrap import resolve_active_products
from composition.recipe_queries import RecipeUnavailable, get_recipe_for_business
from products.application.create_menu import (
    CreateMenu,
    MenuProductUnavailable,
    MenuRecipeUnavailable,
)
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository


def _resolve_menu_products(business_id: int, product_ids: set[int]) -> None:
    try:
        resolve_active_products(business_id=business_id, product_ids=product_ids)
    except ProductsUnavailable as error:
        raise MenuProductUnavailable from error


def _validate_menu_recipe(business_id: int, recipe_id: int) -> None:
    try:
        get_recipe_for_business(business_id=business_id, recipe_id=recipe_id)
    except RecipeUnavailable as error:
        raise MenuRecipeUnavailable from error


@transaction.atomic
def create_menu(*, business_id: int, validated_data: dict) -> int:
    """Compose CreateMenu adapters in one transaction, retaining product locks."""
    return CreateMenu(
        DjangoMenuWriteRepository(),
        resolve_products=_resolve_menu_products,
        validate_recipe=_validate_menu_recipe,
    ).execute(business_id=business_id, validated_data=validated_data)


def get_menu_with_items_for_business(*, business_id: int, menu_id: int):
    """Reload the API response model through the tenant-scoped Django adapter."""
    return DjangoMenuWriteRepository().get_menu_with_items_for_business(
        business_id, menu_id,
    )


@transaction.atomic
def create_menu_item(*, business_id: int, menu_id: int, validated_data: dict):
    """Compose the CreateMenuItem use case and its Django/Catalog/Inventory adapters."""
    from products.application.create_menu_item import CreateMenuItem

    return CreateMenuItem(
        DjangoMenuWriteRepository(),
        resolve_products=_resolve_menu_products,
        validate_recipe=_validate_menu_recipe,
    ).execute(
        business_id=business_id,
        menu_id=menu_id,
        validated_data=validated_data,
    )


def get_menu_item_for_business(*, business_id: int, item_id: int):
    """Reload a created menu item through a tenant-scoped read."""
    return DjangoMenuWriteRepository().get_menu_item_for_business(
        business_id, item_id,
    )
