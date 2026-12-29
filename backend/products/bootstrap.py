from django.db import transaction

from catalog.application.exceptions import ProductsUnavailable
from catalog.bootstrap import resolve_active_products
from composition.recipe_queries import RecipeUnavailable, get_recipe_for_business
from products.application.create_order import CreateOrder
from products.application.create_order_refund import CreateOrderRefund
from products.application.get_order_refund_recovery import GetOrderRefundRecovery
from products.application.get_order_status_history import GetOrderStatusHistory
from products.application.get_order_actual_consumption import GetOrderActualConsumption
from products.application.get_order_payment_events import GetOrderPaymentEvents
from products.application.order_actual_consumption import OrderActualConsumptionInput
from products.application.record_order_actual_consumption import RecordOrderActualConsumption
from products.application.create_order_data import CreateOrderData, CreateOrderItemData
from products.application.create_menu_item import CreateMenuItem
from products.application.delete_menu import DeleteMenu
from products.application.create_menu import (
    CreateMenu,
    MenuProductUnavailable,
    MenuRecipeUnavailable,
)
from products.application.delete_menu_item import DeleteMenuItem
from products.application.delete_order import DeleteOrder
from products.application.order_deletion import OrderDeletionBlocked
from products.application.update_menu_item import UpdateMenuItem
from products.application.update_order_status import UpdateOrderStatus
from products.application.update_order import UpdateOrder
from products.application.update_order_data import UpdateOrderData, UpdateOrderItemData
from products.application.update_menu import (
    UpdateMenu,
    MenuUpdateProductUnavailable,
    MenuUpdateRecipeUnavailable,
)
from products.application.list_menus import ListMenus
from products.application.get_menu import GetMenu
from products.application.get_public_restaurant_menu import GetPublicRestaurantMenu
from products.application.discover_public_restaurants import DiscoverPublicRestaurants
from products.application.get_public_restaurant_profile import GetPublicRestaurantProfile
from products.application.search_public_menu_items import SearchPublicMenuItems
from products.application.get_public_menu_item import GetPublicMenuItem
from products.application.list_orders import ListOrders
from products.application.get_order_detail import GetOrderDetail
from products.infrastructure.django.menu_read_repository import DjangoMenuReadRepository
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.infrastructure.django.order_delete_repository import DjangoOrderDeleteRepository
from products.infrastructure.django.order_refund_repository import DjangoOrderRefundRepository
from products.infrastructure.django.order_refund_read_repository import DjangoOrderRefundReadRepository
from products.infrastructure.django.order_status_history_read_repository import DjangoOrderStatusHistoryReadRepository
from products.infrastructure.django.order_actual_consumption_read_repository import DjangoOrderActualConsumptionReadRepository
from products.services.order_inventory_service import OrderInventoryService
from products.services.order_service import OrderService
from accounts.models import Business, User
from products.infrastructure.django.order_payment_event_read_repository import DjangoOrderPaymentEventReadRepository
from products.infrastructure.django.order_actual_consumption_repository import DjangoOrderActualConsumptionRepository
from products.infrastructure.django.order_status_update_repository import (
    DjangoOrderStatusUpdateRepository,
)
from products.infrastructure.django.create_order_repository import DjangoCreateOrderRepository
from products.infrastructure.django.order_update_repository import DjangoOrderUpdateRepository
from products.infrastructure.django.order_read_repository import DjangoOrderReadRepository
from products.infrastructure.django.order_application_read_repository import (
    DjangoOrderApplicationReadRepository,
)


def record_order_in_person_payment(*, business_id: int, order_id: int, actor_id: int,
                                    idempotency_key, method: str, amount_minor: int,
                                    reference: str = ""):
    """Compose the private, staff-authorized in-person payment receipt workflow."""
    business = Business.objects.get(pk=business_id)
    actor = User.objects.get(pk=actor_id)
    return OrderService.record_in_person_payment(
        business=business,
        order_id=order_id,
        user=actor,
        idempotency_key=idempotency_key,
        method=method,
        amount_minor=amount_minor,
        reference=reference,
    )


def record_order_actual_consumption(*, data: OrderActualConsumptionInput):
    """Compose actual order consumption through its Application port."""
    return RecordOrderActualConsumption(
        DjangoOrderActualConsumptionRepository()
    ).execute(data)


def create_order(*, business_id: int, validated_data: dict, actor_id: int | None = None) -> int:
    """Compose CreateOrder with a tenant-scoped Django persistence adapter."""
    customer = validated_data.get("customer")
    data = CreateOrderData(
        idempotency_key=str(validated_data["idempotency_key"]) if validated_data.get("idempotency_key") else None,
        customer_id=customer.pk if customer is not None else None,
        table=validated_data.get("table"),
        order_type=validated_data["order_type"],
        notes=validated_data.get("notes"),
        items=tuple(
            CreateOrderItemData(
                menu_item_id=item["menu_item_id"],
                quantity=item["quantity"],
                notes=item.get("notes"),
            )
            for item in validated_data["items"]
        ),
        discount=validated_data.get("discount") or 0,
        tax=validated_data.get("tax") or 0,
    )
    return CreateOrder(DjangoCreateOrderRepository()).execute(
        business_id=business_id, actor_id=actor_id, data=data,
    )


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


def list_menus(*, business_id: int):
    """Compose the tenant-scoped menu listing use case."""
    return ListMenus(DjangoMenuReadRepository()).execute(business_id=business_id)


def get_menu_read_model(*, business_id: int, menu_id: int):
    """Compose the tenant-scoped menu detail read use case."""
    return GetMenu(DjangoMenuReadRepository()).execute(
        business_id=business_id,
        menu_id=menu_id,
    )


def get_public_restaurant_menu(*, slug: str):
    """Compose the public active-restaurant menu read use case."""
    return GetPublicRestaurantMenu(DjangoMenuReadRepository()).execute(slug=slug)


@transaction.atomic
def create_menu(*, business_id: int, validated_data: dict) -> int:
    """Compose CreateMenu adapters in one transaction, retaining product locks."""
    return CreateMenu(
        DjangoMenuWriteRepository(),
        resolve_products=_resolve_menu_products,
        validate_recipe=_validate_menu_recipe,
    ).execute(business_id=business_id, validated_data=validated_data)


@transaction.atomic
def delete_order(
    *, business_id: int, order_id: int, actor_id: int | None = None
) -> bool | OrderDeletionBlocked:
    """Compose safe order deletion with its tenant-scoped Django adapter."""
    return DeleteOrder(DjangoOrderDeleteRepository()).execute(
        business_id=business_id,
        order_id=order_id,
        actor_id=actor_id,
    )


@transaction.atomic
def delete_menu(*, business_id: int, menu_id: int) -> bool:
    """Compose DeleteMenu with its tenant-scoped Django persistence adapter."""
    return DeleteMenu(DjangoMenuWriteRepository()).execute(
        business_id=business_id,
        menu_id=menu_id,
    )


def get_menu_for_business(*, business_id: int, menu_id: int):
    """Resolve a menu through a tenant-scoped write repository lookup."""
    return DjangoMenuWriteRepository().get_menu_for_business(business_id, menu_id)


def get_menu_with_items_for_business(*, business_id: int, menu_id: int):
    """Reload the API response model through the tenant-scoped Django adapter."""
    return DjangoMenuWriteRepository().get_menu_with_items_for_business(
        business_id, menu_id,
    )


@transaction.atomic
def create_menu_item(*, business_id: int, menu_id: int, validated_data: dict):
    """Compose the CreateMenuItem use case and its Django/Catalog/Inventory adapters."""
    return CreateMenuItem(
        DjangoMenuWriteRepository(),
        resolve_products=_resolve_menu_products,
        validate_recipe=_validate_menu_recipe,
    ).execute(
        business_id=business_id,
        menu_id=menu_id,
        validated_data=validated_data,
    )


@transaction.atomic
def update_menu_item(*, business_id: int, item_id: int, validated_data: dict):
    """Compose UpdateMenuItem and its Django/Catalog/Inventory adapters."""
    return UpdateMenuItem(
        DjangoMenuWriteRepository(),
        resolve_products=_resolve_menu_products,
        validate_recipe=_validate_menu_recipe,
    ).execute(
        business_id=business_id,
        item_id=item_id,
        validated_data=validated_data,
    )


@transaction.atomic
def delete_menu_item(*, business_id: int, item_id: int) -> bool:
    """Compose DeleteMenuItem with its tenant-scoped Django persistence adapter."""
    return DeleteMenuItem(DjangoMenuWriteRepository()).execute(
        business_id=business_id,
        item_id=item_id,
    )


def get_menu_item_for_business(*, business_id: int, item_id: int):
    """Reload a menu item through a tenant-scoped read."""
    return DjangoMenuWriteRepository().get_menu_item_for_business(
        business_id, item_id,
    )


def _resolve_update_menu_products(business_id: int, product_ids: set[int]) -> None:
    try:
        _resolve_menu_products(business_id, product_ids)
    except MenuProductUnavailable as error:
        raise MenuUpdateProductUnavailable from error


def _validate_update_menu_recipe(business_id: int, recipe_id: int) -> None:
    try:
        _validate_menu_recipe(business_id, recipe_id)
    except MenuRecipeUnavailable as error:
        raise MenuUpdateRecipeUnavailable from error


@transaction.atomic
def update_menu(*, business_id: int, menu_id: int, validated_data: dict) -> int | None:
    """Compose UpdateMenu with tenant-scoped persistence and Catalog/Inventory validation."""
    return UpdateMenu(
        DjangoMenuWriteRepository(),
        resolve_products=_resolve_update_menu_products,
        validate_recipe=_validate_update_menu_recipe,
    ).execute(
        business_id=business_id,
        menu_id=menu_id,
        validated_data=validated_data,
    )


def update_order_status(
    *,
    business_id: int,
    order_id: int,
    actor_id: int | None,
    status: str | None = None,
    payment_status: str | None = None,
    payment_method: str | None = None,
):
    """Compose the order status use case with its Django persistence adapter."""
    return UpdateOrderStatus(DjangoOrderStatusUpdateRepository()).execute(
        business_id=business_id,
        order_id=order_id,
        actor_id=actor_id,
        status=status,
        payment_status=payment_status,
        payment_method=payment_method,
    )


def _build_update_order_data(validated_data: dict) -> UpdateOrderData:
    """Translate serializer values into an immutable ORM-free application DTO."""
    changes = []
    for field, value in validated_data.items():
        if field == "customer":
            value = value.pk if value is not None else None
        elif field == "items":
            value = tuple(
                UpdateOrderItemData(
                    menu_item_id=item["menu_item_id"],
                    quantity=item["quantity"],
                    notes=item.get("notes"),
                )
                for item in value
            )
        changes.append((field, value))
    return UpdateOrderData(changes=tuple(changes))


def update_order(*, business_id: int, order_id: int, actor_id: int | None, validated_data: dict) -> int:
    """Compose UpdateOrder with an ORM adapter and immutable scalar input DTO."""
    data = _build_update_order_data(validated_data)
    return UpdateOrder(DjangoOrderUpdateRepository()).execute(
        business_id=business_id,
        order_id=order_id,
        actor_id=actor_id,
        data=data,
    )


def list_orders_read(
    *, business_id: int, filters: dict[str, str], ordering: str, offset: int, limit: int
):
    """Compose a materialized, tenant-scoped Order list query."""
    return ListOrders(DjangoOrderApplicationReadRepository()).execute(
        business_id=business_id,
        filters=filters,
        ordering=ordering,
        offset=offset,
        limit=limit,
    )


def get_order_detail_read(*, business_id: int, order_id: int):
    """Compose a materialized, tenant-scoped Order detail query."""
    return GetOrderDetail(DjangoOrderApplicationReadRepository()).execute(
        business_id=business_id,
        order_id=order_id,
    )


def get_order_for_business(*, business_id: int, order_id: int):
    """Compatibility bootstrap for create/update responses using the Application query."""
    return get_order_detail_read(business_id=business_id, order_id=order_id)


def get_order_refund_recovery(*, business_id: int, order_id: int):
    """Compose refund recovery through its lock-aware read adapter."""
    return GetOrderRefundRecovery(DjangoOrderRefundReadRepository()).execute(
        business_id=business_id,
        order_id=order_id,
    )


def create_order_refund(
    *,
    business_id: int,
    order_id: int,
    actor_id: int,
    validated_data: dict,
):
    """Compose the refund use case with its Django persistence adapter."""
    return CreateOrderRefund(DjangoOrderRefundRepository()).execute(
        business_id=business_id,
        order_id=order_id,
        actor_id=actor_id,
        **validated_data,
    )


def get_order_payment_events(*, business_id: int, order_id: int):
    """Compose the tenant-scoped payment audit history query."""
    return GetOrderPaymentEvents(DjangoOrderPaymentEventReadRepository()).execute(
        business_id=business_id,
        order_id=order_id,
    )


def get_order_status_history(*, business_id: int, order_id: int):
    """Compose the tenant-scoped order status history query."""
    return GetOrderStatusHistory(DjangoOrderStatusHistoryReadRepository()).execute(
        business_id=business_id,
        order_id=order_id,
    )


def get_order_actual_consumption(*, business_id: int, order_id: int):
    """Compose the tenant-scoped actual order-consumption read query."""
    return GetOrderActualConsumption(
        DjangoOrderActualConsumptionReadRepository(
            resolve_ingredients=OrderInventoryService.resolve_requirement_ingredients
        )
    ).execute(business_id=business_id, order_id=order_id)


def discover_public_restaurants(*, query: str, page: int, page_size: int):
    offset = (page - 1) * page_size
    return DiscoverPublicRestaurants(DjangoMenuReadRepository()).execute(
        query=query, offset=offset, limit=page_size, page=page, page_size=page_size,
    )


def get_public_restaurant_profile(*, slug: str):
    return GetPublicRestaurantProfile(DjangoMenuReadRepository()).execute(slug=slug)


def search_public_menu_items(
    *, slug: str, query: str, category: str, page: int, page_size: int
):
    offset = (page - 1) * page_size
    return SearchPublicMenuItems(DjangoMenuReadRepository()).execute(
        slug=slug, query=query, category=category, offset=offset,
        limit=page_size, page=page, page_size=page_size,
    )


def get_public_menu_item(*, slug: str, item_id: int):
    return GetPublicMenuItem(DjangoMenuReadRepository()).execute(
        slug=slug, item_id=item_id,
    )
