from products.application.ports.menu_delete_repository import (
    MenuDeleteRepository,
)


class DeleteMenu:
    """Delete a menu using scalar tenant and menu identifiers."""

    def __init__(self, repository: MenuDeleteRepository):
        self._repository = repository

    def execute(self, *, business_id: int, menu_id: int) -> bool:
        return self._repository.delete_menu(
            business_id=business_id,
            menu_id=menu_id,
        )
