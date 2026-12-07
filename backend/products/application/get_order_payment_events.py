from products.application.order_payment_event_read import OrderPaymentEventsResult
from products.application.ports.order_payment_event_read_repository import (
    OrderPaymentEventReadRepository,
)


class GetOrderPaymentEvents:
    """Application query for retrieving an order's payment audit history."""

    def __init__(self, repository: OrderPaymentEventReadRepository):
        self._repository = repository

    def execute(
        self, *, business_id: int, order_id: int
    ) -> OrderPaymentEventsResult | None:
        return self._repository.list_for_order(business_id, order_id)
