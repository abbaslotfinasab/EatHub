from accounts.models import Business
from products.services.order_service import OrderService


class CreateOrder:
    """Application boundary for creating an order in an authorized business."""

    def execute(
        self,
        *,
        business_id,
        validated_data,
        user=None,
        idempotency_key=None,
    ):
        business = Business.objects.get(pk=business_id)
        return OrderService.create_order(
            business=business,
            validated_data=validated_data,
            user=user,
            idempotency_key=idempotency_key,
        )
