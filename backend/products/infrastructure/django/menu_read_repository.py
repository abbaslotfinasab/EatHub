"""Django adapter for the application menu read port."""

from accounts.models import Business
from django.db.models import Prefetch

from products.application.menu_read_models import (
    MenuItemReadDTO,
    MenuReadDTO,
    PublicRestaurantMenuReadDTO,
    PublicRestaurantReadDTO,
)
from products.models import Menu, MenuItem


class DjangoMenuReadRepository:
    """Encapsulate tenant/public filters and convert ORM rows to read DTOs."""

    @staticmethod
    def _menu_dto(menu):
        items = tuple(
            MenuItemReadDTO(
                id=item.pk,
                business_id=item.business_id,
                name=item.name,
                description=item.description,
                price=item.price,
                image_url=item.image_url,
                is_available=item.is_available,
                product_id=item.product_id,
                recipe_id=item.recipe_id,
            )
            for item in menu.items.all()
        )
        return MenuReadDTO(
            id=menu.pk,
            business_id=menu.business_id,
            name=menu.name,
            category=menu.category,
            description=menu.description,
            sort_order=menu.sort_order,
            is_active=menu.is_active,
            created_at=menu.created_at,
            updated_at=menu.updated_at,
            items=items,
        )

    @staticmethod
    def _logo_url(business):
        if not business.logo:
            return None
        try:
            return business.logo.url
        except ValueError:
            return None

    def list_for_business(self, business_id):
        menus = (
            Menu.objects.filter(business_id=business_id)
            .prefetch_related("items__product")
            .order_by("sort_order")
        )
        return [self._menu_dto(menu) for menu in menus]

    def get_for_business(self, business_id, menu_id):
        menu = (
            Menu.objects.filter(business_id=business_id)
            .prefetch_related("items__product")
            .filter(pk=menu_id)
            .first()
        )
        return None if menu is None else self._menu_dto(menu)

    def get_public_restaurant_menu(self, slug):
        business = Business.objects.filter(slug=slug, is_active=True).first()
        if business is None:
            return None

        menus = (
            Menu.objects.filter(business_id=business.id, is_active=True)
            .prefetch_related(
                Prefetch("items", queryset=MenuItem.objects.filter(is_available=True))
            )
            .order_by("sort_order")
        )
        restaurant = PublicRestaurantReadDTO(
            id=business.pk,
            name=business.name,
            slug=business.slug,
            description=business.description,
            logo=self._logo_url(business),
            address=business.address,
        )
        return PublicRestaurantMenuReadDTO(
            restaurant=restaurant,
            menus=tuple(self._menu_dto(menu) for menu in menus),
        )
