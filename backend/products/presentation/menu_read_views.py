from django.http import Http404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.bootstrap import get_menu_read_model, list_menus
from products.serializers.menu_serializer import MenuSerializer


class MenuListAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        menus = list_menus(business_id=request.business_id)
        return Response(MenuSerializer(menus, many=True).data)


class MenuDetailAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        menu = get_menu_read_model(business_id=request.business_id, menu_id=pk)
        if menu is None:
            raise Http404
        return Response(MenuSerializer(menu).data)
