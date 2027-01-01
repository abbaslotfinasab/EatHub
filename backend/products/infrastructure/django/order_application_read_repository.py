"""Django adapter for fully materialized, tenant-scoped Order read DTOs."""

from decimal import Decimal

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce

from customer.models import Customer
from financial.models import CustomerTransaction
from products.application.order_read import (
    BusinessRead,
    CustomerAccountRead,
    CustomerRead,
    OrderItemRead,
    OrderRead,
    OrderReadPage,
)
from products.models import Order, OrderItem


class DjangoOrderApplicationReadRepository:
    ALLOWED_ORDERING = {
        "created_at",
        "-created_at",
        "total_amount",
        "-total_amount",
    }
    FILTER_FIELDS = (
        "search",
        "status",
        "order_type",
        "payment_status",
        "payment_method",
        "from_date",
        "to_date",
        "min_total",
        "max_total",
    )

    def _queryset(self, business_id: int, filters: dict[str, str], ordering: str):
        criteria = Q(business_id=business_id)
        search = filters.get("search", "").strip()
        if search:
            criteria &= (
                Q(id__icontains=search)
                | Q(customer__name__icontains=search)
                | Q(customer__phone__icontains=search)
            )
        for field in ("status", "order_type", "payment_status", "payment_method"):
            if filters.get(field):
                criteria &= Q(**{field: filters[field]})
        if filters.get("from_date"):
            criteria &= Q(created_at__date__gte=filters["from_date"])
        if filters.get("to_date"):
            criteria &= Q(created_at__date__lte=filters["to_date"])
        if filters.get("min_total"):
            criteria &= Q(total_amount__gte=Decimal(filters["min_total"]))
        if filters.get("max_total"):
            criteria &= Q(total_amount__lte=Decimal(filters["max_total"]))

        selected = ordering if ordering in self.ALLOWED_ORDERING else "-created_at"
        secondary = "id" if not selected.startswith("-") else "-id"
        return (
            Order.objects.filter(criteria)
            .select_related("customer", "business")
            .order_by(selected, secondary)
        )

    def _materialize(self, orders, business_id: int) -> tuple[OrderRead, ...]:
        orders = tuple(orders)
        if not orders:
            return ()

        customer_ids = {order.customer_id for order in orders if order.customer_id}
        customers: dict[int, CustomerRead] = {}
        customer_rows = (
            Customer.objects.filter(business_id=business_id, pk__in=customer_ids)
            .select_related("account")
            .annotate(
                total_orders=Count("orders", distinct=True),
                total_spent=Coalesce(
                    Sum(
                        "orders__total_amount",
                        filter=Q(orders__status=Order.Status.COMPLETED),
                    ),
                    Value(0),
                    output_field=DecimalField(max_digits=12, decimal_places=2),
                ),
            )
        )
        for customer in customer_rows:
            account = getattr(customer, "account", None)
            customers[customer.pk] = CustomerRead(
                id=customer.pk,
                name=customer.name,
                phone=customer.phone,
                created_at=customer.created_at,
                total_orders=customer.total_orders,
                total_spent=customer.total_spent,
                account=(
                    CustomerAccountRead(balance=account.balance)
                    if account is not None
                    else None
                ),
            )

        order_ids = [order.pk for order in orders]
        items_by_order: dict[int, list[OrderItemRead]] = {
            order_id: [] for order_id in order_ids
        }
        item_rows = OrderItem.objects.filter(order_id__in=order_ids).order_by("pk")
        for item in item_rows:
            items_by_order[item.order_id].append(
                OrderItemRead(
                    id=item.pk,
                    order_id=item.order_id,
                    menu_item_id=item.menu_item_id,
                    menu_item_name=item.menu_item_name,
                    catalog_product_id=item.catalog_product_id,
                    catalog_product_name=item.catalog_product_name,
                    quantity=item.quantity,
                    unit_price=item.unit_price,
                    total_price=item.total_price,
                    notes=item.notes,
                )
            )

        latest_balances: dict[int, Decimal] = {}
        balance_rows = (
            CustomerTransaction.objects.filter(
                order_id__in=order_ids,
                account__business_id=business_id,
            )
            .order_by("order_id", "-created_at", "-pk")
            .values("order_id", "balance_after")
        )
        for row in balance_rows:
            latest_balances.setdefault(row["order_id"], row["balance_after"])

        result = []
        for order in orders:
            business = order.business
            logo = business.logo
            result.append(
                OrderRead(
                    id=order.pk,
                    customer=customers.get(order.customer_id),
                    table=order.table,
                    business=BusinessRead(
                        id=business.pk,
                        name=business.name,
                        slug=business.slug,
                        logo_url=logo.url if logo else None,
                        number=business.number,
                        address=business.address,
                    ),
                    order_type=order.order_type,
                    currency=order.currency,
                    status=order.status,
                    inventory_tracking_enabled=order.inventory_tracking_enabled,
                    payment_method=order.payment_method,
                    payment_status=order.payment_status,
                    subtotal=order.subtotal,
                    discount=order.discount,
                    tax=order.tax,
                    total_amount=order.total_amount,
                    customer_balance=latest_balances.get(order.pk),
                    notes=order.notes,
                    created_at=order.created_at,
                    updated_at=order.updated_at,
                    items=tuple(items_by_order[order.pk]),
                )
            )
        return tuple(result)

    def list_orders(self, query) -> OrderReadPage:
        queryset = self._queryset(
            query.business_id, dict(query.filters), query.ordering
        )
        count = queryset.count()
        rows = queryset[query.offset : query.offset + query.limit]
        return OrderReadPage(
            count=count,
            results=self._materialize(rows, query.business_id),
        )

    def get_order(self, query) -> OrderRead | None:
        order = (
            self._queryset(query.business_id, {}, "-created_at")
            .filter(pk=query.order_id)
            .first()
        )
        if order is None:
            return None
        return self._materialize((order,), query.business_id)[0]
