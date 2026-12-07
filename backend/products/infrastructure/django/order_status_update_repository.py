"""Django adapter for tenant-scoped order status and payment updates."""

from django.contrib.auth import get_user_model
from django.db import transaction

from accounts.models import Business
from products.application.order_status_update_result import OrderStatusUpdateResult
from products.services.order_service import OrderService


class DjangoOrderStatusUpdateRepository:
    """Keep ORM resolution and the legacy domain service inside infrastructure."""

    @transaction.atomic
    def update_status(
        self,
        *,
        business_id: int,
        order_id: int,
        actor_id: int | None,
        status: str | None = None,
        payment_status: str | None = None,
        payment_method: str | None = None,
    ) -> OrderStatusUpdateResult:
        business = Business.objects.get(pk=business_id)
        actor = (
            get_user_model().objects.get(pk=actor_id)
            if actor_id is not None
            else None
        )
        order = OrderService.update_status(
            business=business,
            order_id=order_id,
            status=status,
            payment_status=payment_status,
            payment_method=payment_method,
            user=actor,
        )
        return OrderStatusUpdateResult(
            order_id=order.pk,
            status=order.status,
            payment_status=order.payment_status,
            payment_method=order.payment_method,
        )
