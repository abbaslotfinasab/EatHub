"""Django adapter for the application menu read port."""

from accounts.models import Business
from django.db.models import F, Prefetch, Q

from products.application.menu_read_models import (
    MenuItemReadDTO,
    MenuReadDTO,
    PublicRestaurantMenuReadDTO,
    PublicRestaurantReadDTO,
    PublicMenuItemReadDTO,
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
                Prefetch("items", queryset=MenuItem.objects.filter(business_id=business.pk, is_available=True))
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


    @staticmethod
    def _restaurant_dto(business):
        return PublicRestaurantReadDTO(
            id=business.pk,
            name=business.name,
            slug=business.slug,
            description=business.description,
            logo=DjangoMenuReadRepository._logo_url(business),
            address=business.address,
        )

    @staticmethod
    def _public_menu_item_dto(item):
        return PublicMenuItemReadDTO(
            id=item.pk,
            menu_id=item.menu_id,
            menu_name=item.menu.name,
            category=item.menu.category,
            name=item.name,
            description=item.description,
            price=item.price,
            image_url=item.image_url,
            is_available=item.is_available,
        )

    def list_public_restaurants(self, *, query, offset, limit):
        businesses = Business.objects.filter(is_active=True)
        if query:
            businesses = businesses.filter(
                Q(name__icontains=query)
                | Q(description__icontains=query)
                | Q(address__icontains=query)
            )
        businesses = businesses.order_by("name", "pk")
        count = businesses.count()
        rows = businesses[offset:offset + limit]
        return count, tuple(self._restaurant_dto(row) for row in rows)

    def get_public_restaurant(self, slug):
        business = Business.objects.filter(slug=slug, is_active=True).first()
        return None if business is None else self._restaurant_dto(business)

    def search_public_menu_items(
        self, *, slug, query, category, offset, limit
    ):
        business = Business.objects.filter(slug=slug, is_active=True).first()
        if business is None:
            return None

        items = (
            MenuItem.objects.filter(
                business_id=business.pk,
                menu__business_id=business.pk,
                menu__is_active=True,
                is_available=True,
            )
            .select_related("menu")
            .order_by("menu__sort_order", "menu_id", "pk")
        )
        if query:
            items = items.filter(
                Q(name__icontains=query) | Q(description__icontains=query)
            )
        if category:
            items = items.filter(menu__category__iexact=category)

        count = items.count()
        rows = items[offset:offset + limit]
        return (
            self._restaurant_dto(business),
            count,
            tuple(self._public_menu_item_dto(row) for row in rows),
        )

    def get_public_menu_item(self, *, slug, item_id):
        item = (
            MenuItem.objects.filter(
                pk=item_id,
                business__slug=slug,
                business__is_active=True,
                menu__business_id=F("business_id"),
                menu__is_active=True,
                is_available=True,
            )
            .select_related("menu")
            .first()
        )
        return None if item is None else self._public_menu_item_dto(item)


    def search_table_session_menu_items(
        self, *, business_id: int, query: str, category: str, offset: int, limit: int,
    ):
        """Return available menu items for one trusted TableSession tenant.

        Unlike public-slug discovery, this query accepts only the server-resolved
        business ID from ExecutionContext and never accepts a tenant selector
        from capability arguments.
        """
        business = Business.objects.filter(pk=business_id, is_active=True).first()
        if business is None:
            return ()

        items = MenuItem.objects.filter(
            business_id=business.pk,
            business__is_active=True,
            menu__business_id=business.pk,
            menu__is_active=True,
            is_available=True,
        ).select_related("menu").order_by("menu__sort_order", "menu_id", "pk")
        if query:
            items = items.filter(Q(name__icontains=query) | Q(description__icontains=query))
        if category:
            items = items.filter(menu__category__iexact=category)

        # Fetch one extra row to signal truncation without an unbounded count().
        rows = tuple(items[offset: offset + limit + 1])
        return tuple(self._public_menu_item_dto(row) for row in rows)
