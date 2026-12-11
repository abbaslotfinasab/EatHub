from typing import Protocol

from products.application.menu_read_models import (
    MenuReadDTO,
    PublicRestaurantMenuReadDTO,
    PublicRestaurantReadDTO,
    PublicRestaurantPageReadDTO,
    PublicMenuItemReadDTO,
)


class MenuReadRepository(Protocol):
    """Scalar/DTO-only persistence port for menu read use cases."""

    def list_for_business(self, business_id: int) -> list[MenuReadDTO]:
        ...

    def get_for_business(self, business_id: int, menu_id: int) -> MenuReadDTO | None:
        ...

    def get_public_restaurant_menu(self, slug: str) -> PublicRestaurantMenuReadDTO | None:
        ...


    def list_public_restaurants(
        self, *, query: str, offset: int, limit: int
    ) -> tuple[int, tuple[PublicRestaurantReadDTO, ...]]:
        ...

    def get_public_restaurant(self, slug: str) -> PublicRestaurantReadDTO | None:
        ...

    def search_public_menu_items(
        self, *, slug: str, query: str, category: str, offset: int, limit: int
    ) -> tuple[PublicRestaurantReadDTO, int, tuple[PublicMenuItemReadDTO, ...]] | None:
        ...

    def get_public_menu_item(
        self, *, slug: str, item_id: int
    ) -> PublicMenuItemReadDTO | None:
        ...


    def search_table_session_menu_items(
        self, *, business_id: int, query: str, category: str, offset: int, limit: int
    ) -> tuple[PublicMenuItemReadDTO, ...]:
        """Read available menu items for one server-resolved TableSession tenant."""
        ...
