from products.application.ports.menu_read_repository import MenuReadRepository


class GetPublicRestaurantProfile:
    def __init__(self, repository: MenuReadRepository):
        self._repository = repository

    def execute(self, *, slug: str):
        return self._repository.get_public_restaurant(slug)
