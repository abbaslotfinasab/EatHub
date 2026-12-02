from products.application.ports.menu_read_repository import MenuReadRepository


class GetMenu:
    def __init__(self, repository: MenuReadRepository):
        self._repository = repository

    def execute(self, *, business_id: int, menu_id: int):
        return self._repository.get_for_business(business_id, menu_id)
