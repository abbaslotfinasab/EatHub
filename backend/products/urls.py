from django.urls import path

from products.views import *
from products.presentation.menu_create_views import MenuCreateAPIView as DtoMenuCreateAPIView
from products.presentation.menu_update_views import MenuUpdateAPIView as DtoMenuUpdateAPIView
from products.presentation.menu_delete_views import MenuDeleteAPIView as DtoMenuDeleteAPIView
from products.presentation.menu_item_create_views import MenuItemCreateAPIView as DtoMenuItemCreateAPIView
from products.presentation.menu_item_delete_views import MenuItemDeleteAPIView as DtoMenuItemDeleteAPIView
from products.presentation.menu_item_update_views import MenuItemUpdateAPIView as DtoMenuItemUpdateAPIView
from products.presentation.public_menu_read_views import PublicRestaurantMenuAPIView\nfrom products.presentation.menu_read_views import (
    MenuDetailAPIView as DtoMenuDetailAPIView,
    MenuListAPIView as DtoMenuListAPIView,
)
from products.presentation.order_read_views import (
    OrderDetailAPIView as DtoOrderDetailAPIView,
    OrderListAPIView as DtoOrderListAPIView,
)
from products.presentation.order_status_history_read_views import (
    OrderStatusHistoryAPIView as DtoOrderStatusHistoryAPIView,
)
from products.presentation.order_payment_event_read_views import (
    OrderPaymentEventListAPIView as DtoOrderPaymentEventListAPIView,
)
from products.presentation.order_status_update_views import (
    OrderStatusUpdateAPIView as DtoOrderStatusUpdateAPIView,
)
from products.presentation.order_actual_consumption_views import (
    OrderActualConsumptionAPIView as DtoOrderActualConsumptionAPIView,
)
from products.presentation.order_delete_views import (
    OrderDeleteAPIView as DtoOrderDeleteAPIView,
)
from products.presentation.order_create_views import (
    OrderCreateAPIView as DtoOrderCreateAPIView,
)
from products.presentation.order_update_views import (
    OrderUpdateAPIView as DtoOrderUpdateAPIView,
)
from products.presentation.order_refund_views import (
    OrderRefundAPIView as DtoOrderRefundAPIView,
)
from customer.presentation.views import (
    CustomerListAPIView,
    CustomerCreateAPIView,
    CustomerDetailAPIView,
    CustomerUpdateAPIView,
    CustomerDeleteAPIView,
)
from financial.views import (
    CustomerAccountDetailAPIView,
    CustomerCreditAPIView,
    CustomerTransactionListAPIView,
    CustomerDebitAPIView,
    CustomerAdjustAPIView,
)


app_name = "products"

urlpatterns = [
    # ==========================
    # Public Menu
    # ==========================
    path(
        "<slug:slug>/menu/",
        PublicRestaurantMenuAPIView.as_view(),
        name="public-menu",
    ),

    # ==========================
    # Menus
    # ==========================
    path(
        "menus/",
        DtoMenuListAPIView.as_view(),
        name="menu-list",
    ),
    path(
        "menus/create/",
        DtoMenuCreateAPIView.as_view(),
        name="menu-create",
    ),
    path(
        "menus/<int:pk>/",
        DtoMenuDetailAPIView.as_view(),
        name="menu-detail",
    ),
    path(
        "menus/<int:pk>/update/",
        DtoMenuUpdateAPIView.as_view(),
        name="menu-update",
    ),
    path(
        "menus/<int:pk>/delete/",
        DtoMenuDeleteAPIView.as_view(),
        name="menu-delete",
    ),

    # ==========================
    # Menu Items
    # ==========================
    path(
        "menus/<int:menu_id>/items/create/",
        DtoMenuItemCreateAPIView.as_view(),
        name="menu-item-create",
    ),
    path(
        "menu-items/<int:pk>/update/",
        DtoMenuItemUpdateAPIView.as_view(),
        name="menu-item-update",
    ),
    path(
        "menu-items/<int:pk>/delete/",
        DtoMenuItemDeleteAPIView.as_view(),
        name="menu-item-delete",
    ),

    # ==========================
    # Orders
    # ==========================
    path(
        "orders/",
        DtoOrderCreateAPIView.as_view(),
        name="order-create",
    ),
    path(
        "orders/list/",
        DtoOrderListAPIView.as_view(),
        name="order-list",
    ),
    path(
        "orders/<int:pk>/",
        DtoOrderDetailAPIView.as_view(),
        name="order-detail",
    ),
    path(
        "orders/<int:order_id>/status/",
        DtoOrderStatusUpdateAPIView.as_view(),
        name="order-status-update",
    ),
    path(
        "orders/<int:order_id>/payment-events/",
        DtoOrderPaymentEventListAPIView.as_view(),
        name="order-payment-events",
    ),
    path(
        "orders/<int:order_id>/history/",
        DtoOrderStatusHistoryAPIView.as_view(),
        name="order-status-history",
    ),
    path(
        "orders/<int:order_id>/consumption/",
        DtoOrderActualConsumptionAPIView.as_view(),
        name="order-actual-consumption",
    ),
    path(
        "orders/<int:order_id>/refund/",
        DtoOrderRefundAPIView.as_view(),
        name="order-refund",
    ),

    path(
        "orders/<int:pk>/update/",
        DtoOrderUpdateAPIView.as_view(),
        name="order-update",
    ),

    path(
        "orders/<int:pk>/delete/",
        DtoOrderDeleteAPIView.as_view(),
        name="order-delete",
    ),

    # ==========================
    # Customers
    # ==========================
    path(
        "customers/",
        CustomerListAPIView.as_view(),
        name="customer-list",
    ),


    path(
        "customers/create",
        CustomerCreateAPIView.as_view(),
        name="customer-create",
    ),

    path(
        "customers/<int:pk>/",
        CustomerDetailAPIView.as_view(),
        name="customer-detail",
    ),

    path(
        "customers/<int:pk>/update/",
        CustomerUpdateAPIView.as_view(),
        name="customer-update",
    ),

    path(
        "customers/<int:pk>/delete/",
        CustomerDeleteAPIView.as_view(),
        name="customer-delete",
    ),

    # ==========================
    # Customer Account
    # ==========================

    path(
        "customers/<int:customer_id>/account/",
        CustomerAccountDetailAPIView.as_view(),
        name="customer-account",
    ),

    path(
        "customers/<int:customer_id>/credit/",
        CustomerCreditAPIView.as_view(),
        name="customer-credit",
    ),

    path(
        "customers/<int:customer_id>/transactions/",
        CustomerTransactionListAPIView.as_view(),
        name="customer-transactions",
    ),
    path(
        "customers/<int:customer_id>/debit/",
        CustomerDebitAPIView.as_view(),
        name="customer-debit",
    ),

    path(
        "customers/<int:customer_id>/adjust/",
        CustomerAdjustAPIView.as_view(),
        name="customer-adjust",
    ),

]
