from django.http import Http404
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from products.bootstrap import (
    discover_public_restaurants,
    get_public_menu_item,
    get_public_restaurant_profile,
    search_public_menu_items,
)
from products.presentation.public_api_serializers import (
    PublicMenuItemOutputSerializer,
    PublicMenuItemQuerySerializer,
    PublicRestaurantOutputSerializer,
    PublicRestaurantQuerySerializer,
)
from products.serializers.menu_serializer import PublicRestaurantSerializer


class PublicRestaurantListAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        query = PublicRestaurantQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        result = discover_public_restaurants(
            query=params.get("q", ""),
            page=params["page"],
            page_size=params["page_size"],
        )
        return Response({
            "count": result.count,
            "page": result.page,
            "page_size": result.page_size,
            "results": PublicRestaurantOutputSerializer(result.results, many=True).data,
        })


class PublicRestaurantDetailAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, slug):
        restaurant = get_public_restaurant_profile(slug=slug)
        if restaurant is None:
            raise Http404
        return Response({
            "restaurant": PublicRestaurantOutputSerializer(restaurant).data,
        })


class PublicMenuItemSearchAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, slug):
        query = PublicMenuItemQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        result = search_public_menu_items(
            slug=slug,
            query=params.get("q", ""),
            category=params.get("category", ""),
            page=params["page"],
            page_size=params["page_size"],
        )
        if result is None:
            raise Http404
        return Response({
            "restaurant": PublicRestaurantOutputSerializer(result.restaurant).data,
            "count": result.count,
            "page": result.page,
            "page_size": result.page_size,
            "results": PublicMenuItemOutputSerializer(result.results, many=True).data,
        })


class PublicMenuItemDetailAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, slug, item_id):
        item = get_public_menu_item(slug=slug, item_id=item_id)
        if item is None:
            raise Http404
        return Response({
            "item": PublicMenuItemOutputSerializer(item).data,
        })
