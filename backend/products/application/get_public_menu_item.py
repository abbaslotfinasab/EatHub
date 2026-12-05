from products.application.ports.menu_read_repository import MenuReadRepository


class GetPublicMenuItem:
    def __init__(self, repository: MenuReadRepository):
        self._repository = repository

    def execute(self, *, slug: str, item_id: int):
        return self._repository.get_public_menu_item(slug=slug, item_id=item_id)
