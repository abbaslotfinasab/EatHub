from django.http import Http404
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from products.bootstrap import get_public_restaurant_menu
from products.serializers.menu_serializer import (
    PublicMenuSerializer,
    PublicRestaurantSerializer,
)


class PublicRestaurantMenuAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, slug):
        result = get_public_restaurant_menu(slug=slug)
        if result is None:
            raise Http404

        return Response({
            "restaurant": PublicRestaurantSerializer(result.restaurant).data,
            "menus": PublicMenuSerializer(result.menus, many=True).data,
        })
