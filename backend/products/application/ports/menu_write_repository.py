from typing import Protocol


class MenuWriteRepository(Protocol):
    """Persistence port for creating a business-scoped menu and its items."""

    def create_menu_with_items(
        self,
        *,
        business_id: int,
        menu_data: dict,
        items_data: list[dict],
    ) -> int:
        """Persist the menu aggregate and return its identifier."""
