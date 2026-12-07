from typing import Protocol


class MenuDeleteRepository(Protocol):
    """Persistence boundary for tenant-scoped menu deletion."""

    def delete_menu(self, *, business_id: int, menu_id: int) -> bool: ...
