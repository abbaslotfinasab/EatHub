from products.application.ports.menu_read_repository import MenuReadRepository
from products.application.menu_read_models import PublicMenuItemPageReadDTO


class SearchPublicMenuItems:
    def __init__(self, repository: MenuReadRepository):
        self._repository = repository

    def execute(
        self, *, slug: str, query: str, category: str, offset: int,
        limit: int, page: int, page_size: int,
    ):
        result = self._repository.search_public_menu_items(
            slug=slug, query=query, category=category, offset=offset, limit=limit,
        )
        if result is None:
            return None
        restaurant, count, items = result
        return PublicMenuItemPageReadDTO(
            restaurant=restaurant, count=count, page=page,
            page_size=page_size, results=items,
        )
