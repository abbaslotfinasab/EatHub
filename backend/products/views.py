from django.http import Http404

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from products.serializers.menu_serializer import PublicRestaurantSerializer, PublicMenuSerializer
from products.infrastructure.django.menu_read_repository import DjangoMenuReadRepository


class PublicRestaurantMenuAPIView(APIView):

    permission_classes = [AllowAny]

    def get(self, request, slug):
        repository = DjangoMenuReadRepository()
        business = repository.get_active_business_by_slug(slug)
        if business is None:
            raise Http404

        menus = repository.list_public_for_business(business.id)

        return Response({
            "restaurant":
                PublicRestaurantSerializer(
                    business
                ).data,

            "menus":
                PublicMenuSerializer(
                    menus,
                    many=True
                ).data,
        })
