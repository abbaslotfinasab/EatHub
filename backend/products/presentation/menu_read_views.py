from django.http import Http404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.infrastructure.django.menu_read_repository import DjangoMenuReadRepository
from products.serializers.menu_serializer import MenuSerializer


class MenuListAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        menus = DjangoMenuReadRepository().list_for_business(request.business_id)
        return Response(MenuSerializer(menus, many=True).data)


class MenuDetailAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        menu = DjangoMenuReadRepository().get_for_business(request.business_id, pk)
        if menu is None:
            raise Http404
        return Response(MenuSerializer(menu).data)
