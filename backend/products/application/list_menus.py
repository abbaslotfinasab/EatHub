from products.application.ports.menu_read_repository import MenuReadRepository


class ListMenus:
    def __init__(self, repository: MenuReadRepository):
        self._repository = repository

    def execute(self, *, business_id: int):
        return self._repository.list_for_business(business_id)
