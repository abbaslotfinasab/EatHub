from typing import Protocol

from products.application.menu_read_models import (
    MenuReadDTO,
    PublicRestaurantMenuReadDTO,
)


class MenuReadRepository(Protocol):
    """Scalar/DTO-only persistence port for menu read use cases."""

    def list_for_business(self, business_id: int) -> list[MenuReadDTO]:
        ...

    def get_for_business(self, business_id: int, menu_id: int) -> MenuReadDTO | None:
        ...

    def get_public_restaurant_menu(self, slug: str) -> PublicRestaurantMenuReadDTO | None:
        ...
