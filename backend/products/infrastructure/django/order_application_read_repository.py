"""Materialized tenant-scoped adapter for the Order List/Detail application queries."""
from decimal import Decimal

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce

from customer.models import Customer
from financial.models import CustomerTransaction
from products.application.order_read import OrderReadPage
from products.models import Order, OrderItem


class DjangoOrderApplicationReadRepository:
    def _queryset(self, business_id, filters, ordering):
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
        allowed = {"created_at", "-created_at", "total_amount", "-total_amount"}
        selected = ordering if ordering in allowed else "-created_at"
        return Order.objects.filter(criteria).select_related(
            "customer", "business"
        ).order_by(selected, "id" if not selected.startswith("-") else "-id")

    def _materialize(self, orders, business_id):
        orders = list(orders)
        if not orders:
            return ()
        customer_ids = {o.customer_id for o in orders if o.customer_id}
        customers = {}
        customer_rows = Customer.objects.filter(
            business_id=business_id, pk__in=customer_ids
        ).select_related("account").annotate(
            total_orders=Count("orders", distinct=True),
            total_spent=Coalesce(
                Sum("orders__total_amount", filter=Q(orders__status=Order.Status.COMPLETED)),
                Value(0), output_field=DecimalField(max_digits=12, decimal_places=2),
            ),
        )
        for c in customer_rows:
            account = getattr(c, "account", None)
            customers[c.pk] = {
                "id": c.pk, "name": c.name, "phone": c.phone,
                "created_at": c.created_at, "total_orders": c.total_orders,
                "total_spent": c.total_spent,
                "account": {"balance": account.balance} if account else None,
            }
        ids = [o.pk for o in orders]
        items = {order_id: [] for order_id in ids}
        for item in OrderItem.objects.filter(order_id__in=ids).order_by("pk"):
            items[item.order_id].append({
                "id": item.pk, "order_id": item.order_id,
                "menu_item_id": item.menu_item_id, "menu_item_name": item.menu_item_name,
                "catalog_product_id": item.catalog_product_id,
                "catalog_product_name": item.catalog_product_name,
                "quantity": item.quantity, "unit_price": item.unit_price,
                "total_price": item.total_price, "notes": item.notes,
            })
        balances = {}
        for row in CustomerTransaction.objects.filter(\n            order_id__in=ids, account__business_id=business_id\n        ).order_by(
            "order_id", "-created_at", "-pk"
        ).values("order_id", "balance_after"):
            balances.setdefault(row["order_id"], row["balance_after"])
        result = []
        for o in orders:
            b = o.business
            result.append({
                "id": o.pk,
                "customer": customers.get(o.customer_id) if o.customer_id else None,
                "table": o.table,
                "business": {
                    "id": b.pk, "name": b.name, "slug": b.slug,
                    "logo": b.logo.url if b.logo else None,
                    "number": b.number, "address": b.address,
                },
                "order_type": o.order_type, "status": o.status,
                "inventory_tracking_enabled": o.inventory_tracking_enabled,
                "payment_method": o.payment_method, "payment_status": o.payment_status,
                "subtotal": o.subtotal, "discount": o.discount, "tax": o.tax,
                "total_amount": o.total_amount,
                "customer_balance": balances.get(o.pk),
                "notes": o.notes, "created_at": o.created_at,
                "updated_at": o.updated_at, "items": items[o.pk],
            })
        return tuple(result)

    def list_orders(self, query):
        queryset = self._queryset(
            query.business_id, dict(query.filters), query.ordering
        )
        count = queryset.count()
        rows = queryset[query.offset:query.offset + query.limit]
        return OrderReadPage(
            count=count, results=self._materialize(rows, query.business_id)
        )

    def get_order(self, query):
        order = self._queryset(query.business_id, {}, "-created_at").filter(
            pk=query.order_id
        ).first()
        if order is None:
            return None
        return self._materialize((order,), query.business_id)[0]
