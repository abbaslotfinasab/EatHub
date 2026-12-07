from django.urls import path

from products.presentation.public_api_views import (
    PublicMenuItemDetailAPIView,
    PublicMenuItemSearchAPIView,
    PublicRestaurantDetailAPIView,
    PublicRestaurantListAPIView,
)
from products.presentation.public_menu_read_views import PublicRestaurantMenuAPIView


app_name = "public"

urlpatterns = [
    path("restaurants/", PublicRestaurantListAPIView.as_view(), name="restaurant-list"),
    path("restaurants/<slug:slug>/", PublicRestaurantDetailAPIView.as_view(), name="restaurant-detail"),
    path("restaurants/<slug:slug>/menu/", PublicRestaurantMenuAPIView.as_view(), name="restaurant-menu"),
    path("restaurants/<slug:slug>/menu/items/", PublicMenuItemSearchAPIView.as_view(), name="menu-item-search"),
    path("restaurants/<slug:slug>/menu/items/<int:item_id>/", PublicMenuItemDetailAPIView.as_view(), name="menu-item-detail"),
]
