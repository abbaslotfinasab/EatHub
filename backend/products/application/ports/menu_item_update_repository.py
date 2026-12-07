from typing import Protocol


class MenuItemUpdateRepository(Protocol):
    """Persistence boundary for tenant-scoped menu-item updates."""

    def update_menu_item(
        self, *, business_id: int, item_id: int, item_data: dict
    ) -> int | None: ...
