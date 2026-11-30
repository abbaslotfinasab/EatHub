from accounts.models import Business
from products.services.order_service import OrderService


class UpdateOrderStatus:
    """Application boundary for tenant-scoped order status mutations."""

    def execute(
        self,
        *,
        business_id,
        order_id,
        user,
        status=None,
        payment_status=None,
        payment_method=None,
    ):
        business = Business.objects.get(pk=business_id)
        return OrderService.update_status(
            business=business,
            order_id=order_id,
            status=status,
            payment_status=payment_status,
            payment_method=payment_method,
            user=user,
        )
