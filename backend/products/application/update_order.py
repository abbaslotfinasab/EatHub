from accounts.models import Business
from products.services.order_service import OrderService


class UpdateOrder:
    """Application boundary for tenant-scoped order mutations."""

    def execute(self, *, business_id, order_id, validated_data, user=None):
        business = Business.objects.get(pk=business_id)
        return OrderService.update_order(
            business=business,
            order_id=order_id,
            validated_data=validated_data,
            user=user,
        )
