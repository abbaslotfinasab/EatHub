from typing import Protocol


class MenuItemWriteRepository(Protocol):
    """Persistence boundary for tenant-scoped menu-item creation."""

    def menu_exists_for_business(self, *, business_id: int, menu_id: int) -> bool: ...

    def create_menu_item(
        self, *, business_id: int, menu_id: int, item_data: dict
    ) -> int | None: ...
