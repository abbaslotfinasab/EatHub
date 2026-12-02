from typing import Protocol


class MenuItemDeleteRepository(Protocol):
    """Persistence boundary for tenant-scoped menu-item deletion."""

    def delete_menu_item(self, *, business_id: int, item_id: int) -> bool: ...
