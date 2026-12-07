from products.application.ports.menu_item_delete_repository import (
    MenuItemDeleteRepository,
)


class DeleteMenuItem:
    """Delete one menu item using scalar tenant and item identifiers."""

    def __init__(self, repository: MenuItemDeleteRepository):
        self._repository = repository

    def execute(self, *, business_id: int, item_id: int) -> bool:
        return self._repository.delete_menu_item(
            business_id=business_id,
            item_id=item_id,
        )
