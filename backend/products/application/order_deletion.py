from dataclasses import dataclass


@dataclass(frozen=True)
class OrderDeletionSnapshot:
    """Scalar facts required to decide whether an order can be deleted."""

    status: str
    payment_status: str
    has_inventory_history: bool
    has_wallet_transactions: bool


@dataclass(frozen=True)
class OrderDeletionBlocked:
    """Safe, user-displayable reason why an order cannot be deleted."""

    message: str


INVENTORY_HISTORY_MESSAGE = (
    "Orders with inventory history must be cancelled, not deleted."
)
FINANCIAL_HISTORY_MESSAGE = (
    "Only unsettled orders without wallet transactions can be deleted."
)
