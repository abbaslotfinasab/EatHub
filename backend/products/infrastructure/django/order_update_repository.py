"""Django adapter for tenant-scoped order updates."""

from django.contrib.auth import get_user_model
from django.db import transaction

from accounts.models import Business
from products.application.update_order_data import UpdateOrderData, UpdateOrderItemData
from products.models import Customer
from products.services.order_service import OrderService


class DjangoOrderUpdateRepository:
    """Resolve ORM records and delegate the existing transactional domain workflow."""

    @staticmethod
    def _to_validated_data(data: UpdateOrderData) -> dict:
        validated_data = {}
        for field, value in data.changes:
            if field == "customer":
                validated_data[field] = (
                    Customer.objects.get(pk=value) if value is not None else None
                )
            elif field == "items":
                validated_data[field] = [
                    {
                        "menu_item_id": item.menu_item_id,
                        "quantity": item.quantity,
                        "notes": item.notes,
                    }
                    for item in value
                    if isinstance(item, UpdateOrderItemData)
                ]
            else:
                validated_data[field] = value
        return validated_data

    @transaction.atomic
    def update_order(
        self,
        *,
        business_id: int,
        order_id: int,
        actor_id: int | None,
        data: UpdateOrderData,
    ) -> int:
        business = Business.objects.get(pk=business_id)
        actor = (
            get_user_model().objects.get(pk=actor_id)
            if actor_id is not None
            else None
        )
        order = OrderService.update_order(
            business=business,
            order_id=order_id,
            validated_data=self._to_validated_data(data),
            user=actor,
        )
        return order.pk
