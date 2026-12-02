from typing import Protocol


class MenuUpdateRepository(Protocol):
    """Persistence port for tenant-scoped updates of a menu aggregate."""

    def update_menu(
        self,
        *,
        business_id: int,
        menu_id: int,
        menu_data: dict,
        items_data: list[dict] | None,
    ) -> int | None:
        """Update a menu and optionally synchronize its items; return its ID."""
