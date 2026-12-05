from products.application.ports.menu_read_repository import MenuReadRepository
from products.application.menu_read_models import PublicRestaurantPageReadDTO


class DiscoverPublicRestaurants:
    def __init__(self, repository: MenuReadRepository):
        self._repository = repository

    def execute(self, *, query: str, offset: int, limit: int, page: int, page_size: int):
        count, results = self._repository.list_public_restaurants(
            query=query, offset=offset, limit=limit,
        )
        return PublicRestaurantPageReadDTO(
            count=count, page=page, page_size=page_size, results=results,
        )
