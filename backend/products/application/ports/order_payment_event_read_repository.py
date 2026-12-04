from typing import Protocol

from products.application.order_payment_event_read import OrderPaymentEventsResult


class OrderPaymentEventReadRepository(Protocol):
    """Read boundary for tenant-scoped immutable payment audit events."""

    def list_for_order(
        self, business_id: int, order_id: int
    ) -> OrderPaymentEventsResult | None: ...
