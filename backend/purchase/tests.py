from datetime import date, timedelta
from decimal import Decimal
import inspect
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.enums import RoleCode
from accounts.models import Business, Membership, Permission, Role, RolePermission, User
from accounts.services.rbac_initializer import RBACInitializer
from core.enums import PermissionCode
from purchase.domain.entities.supplier import Supplier
from purchase.domain.entities.requisition import (
    PurchaseRequisition,
    PurchaseRequisitionItem,
)
from purchase.domain.enums.requisition_status import RequisitionStatus
from purchase.domain.entities.purchase_order import (
    PurchaseOrder,
    PurchaseOrderItem,
)
from purchase.domain.enums.purchase_order_status import PurchaseOrderStatus
from purchase.infrastructure.persistence.django.repositories.purchase_order_repository import (
    DjangoPurchaseOrderRepository,
)
from purchase.infrastructure.persistence.django.repositories.requisition_repository import (
    DjangoRequisitionRepository,
)
from purchase.infrastructure.persistence.django.repositories.supplier_repository import (
    DjangoSupplierRepository,
)
from purchase.models import (
    PurchaseOrder as DjangoPurchaseOrder,
    PurchaseOrderItem as DjangoPurchaseOrderItem,
    PurchaseRequisition as DjangoPurchaseRequisition,
    PurchaseRequisitionDecision,
    PurchaseRequisitionItem as DjangoPurchaseRequisitionItem,
    Supplier as DjangoSupplier,
)
from inventory.models import Ingredient


class DjangoSupplierRepositoryTests(TestCase):
    def setUp(self) -> None:
        self.business_1 = Business.objects.create(name="Business One")
        self.business_2 = Business.objects.create(name="Business Two")
        self.repository = DjangoSupplierRepository()

    def create_supplier(
        self,
        business_id: int,
        name: str,
        **kwargs: object,
    ) -> Supplier:
        return self.repository.save(
            Supplier(
                id=None,
                business_id=business_id,
                name=name,
                **kwargs,
            )
        )

    def test_save_creates_supplier(self) -> None:
        supplier = self.create_supplier(
            self.business_1.id,
            "Test Supplier",
            phone="123",
        )

        model = DjangoSupplier.objects.get(id=supplier.id)

        self.assertEqual(model.business_id, self.business_1.id)
        self.assertEqual(model.name, "Test Supplier")
        self.assertEqual(supplier.business_id, self.business_1.id)
        self.assertEqual(supplier.phone, "123")

    def test_get_by_id_for_business_returns_supplier(self) -> None:
        supplier = self.create_supplier(
            self.business_1.id,
            "Test Supplier",
        )

        result = self.repository.get_by_id_for_business(
            supplier.id,
            self.business_1.id,
        )

        self.assertIsNotNone(result)
        self.assertEqual(result.id, supplier.id)
        self.assertEqual(result.business_id, self.business_1.id)

    def test_get_by_id_for_business_hides_other_business_supplier(self) -> None:
        supplier = self.create_supplier(
            self.business_1.id,
            "Test Supplier",
        )

        result = self.repository.get_by_id_for_business(
            supplier.id,
            self.business_2.id,
        )

        self.assertIsNone(result)

    def test_list_search_is_tenant_scoped(self) -> None:
        supplier_1 = self.create_supplier(
            self.business_1.id,
            "Restaurant Supplier ABC",
        )
        self.create_supplier(
            self.business_2.id,
            "Restaurant Supplier ABC",
        )

        result = self.repository.list(
            self.business_1.id,
            search="Supplier ABC",
        )

        self.assertEqual([supplier.id for supplier in result], [supplier_1.id])

    def test_list_filters_by_active_status(self) -> None:
        active_supplier = self.create_supplier(
            self.business_1.id,
            "Active Supplier",
        )
        self.create_supplier(
            self.business_1.id,
            "Inactive Supplier",
            is_active=False,
        )

        result = self.repository.list(
            self.business_1.id,
            is_active=True,
        )

        self.assertEqual([supplier.id for supplier in result], [active_supplier.id])

    def test_exists_by_name_is_tenant_scoped_and_supports_exclusion(self) -> None:
        supplier_1 = self.create_supplier(self.business_1.id, "ABC")
        self.create_supplier(self.business_2.id, "ABC")

        self.assertTrue(
            self.repository.exists_by_name(self.business_1.id, "ABC")
        )
        self.assertTrue(
            self.repository.exists_by_name(self.business_2.id, "ABC")
        )
        self.assertFalse(
            self.repository.exists_by_name(
                self.business_1.id,
                "ABC",
                exclude_id=supplier_1.id,
            )
        )

    def test_save_updates_mutable_fields(self) -> None:
        supplier = self.create_supplier(self.business_1.id, "Original")
        supplier.name = "Updated"
        supplier.phone = "123"
        supplier.email = "supplier@example.com"
        supplier.address = "Address"
        supplier.tax_number = "TAX-1"
        supplier.notes = "Notes"
        supplier.is_active = False

        result = self.repository.save(supplier)
        model = DjangoSupplier.objects.get(id=supplier.id)

        self.assertEqual(result.name, "Updated")
        self.assertEqual(model.name, "Updated")
        self.assertEqual(model.phone, "123")
        self.assertEqual(model.email, "supplier@example.com")
        self.assertEqual(model.address, "Address")
        self.assertEqual(model.tax_number, "TAX-1")
        self.assertEqual(model.notes, "Notes")
        self.assertFalse(model.is_active)

    def test_save_rejects_cross_business_update(self) -> None:
        supplier = self.create_supplier(self.business_1.id, "Test Supplier")
        malicious_supplier = Supplier(
            id=supplier.id,
            business_id=self.business_2.id,
            name="Moved Supplier",
        )

        with self.assertRaises(ValueError):
            self.repository.save(malicious_supplier)

        model = DjangoSupplier.objects.get(id=supplier.id)
        self.assertEqual(model.business_id, self.business_1.id)
        self.assertEqual(model.name, "Test Supplier")


class DjangoRequisitionRepositoryTests(TestCase):
    def setUp(self) -> None:
        self.business_1 = Business.objects.create(name="Business One")
        self.business_2 = Business.objects.create(name="Business Two")
        self.user_1 = User.objects.create_user(
            email="requester-one@example.com",
            password="password",
            name="Requester One",
            number="2001",
        )
        self.user_2 = User.objects.create_user(
            email="requester-two@example.com",
            password="password",
            name="Requester Two",
            number="2002",
        )
        self.ingredient_1 = self.create_ingredient(
            self.business_1,
            "Ingredient One",
        )
        self.ingredient_2 = self.create_ingredient(
            self.business_1,
            "Ingredient Two",
        )
        self.other_ingredient = self.create_ingredient(
            self.business_2,
            "Other Ingredient",
        )
        self.repository = DjangoRequisitionRepository()

    @staticmethod
    def create_ingredient(business: Business, name: str) -> Ingredient:
        return Ingredient.objects.create(
            business=business,
            name=name,
            unit=Ingredient.Unit.KG,
        )

    def create_requisition(
        self,
        *,
        business_id: int | None = None,
        requested_by_id: int | None = None,
        status: RequisitionStatus = RequisitionStatus.DRAFT,
        reason: str = "Stock replenishment",
        items: list[PurchaseRequisitionItem] | None = None,
    ) -> PurchaseRequisition:
        return self.repository.save(
            PurchaseRequisition(
                id=None,
                business_id=business_id or self.business_1.id,
                requested_by_id=requested_by_id or self.user_1.id,
                status=status,
                reason=reason,
                items=items
                or [
                    PurchaseRequisitionItem(
                        ingredient_id=self.ingredient_1.id,
                        quantity=1,
                        note="Needed",
                    )
                ],
            )
        )

    def test_save_creates_requisition_with_multiple_items(self) -> None:
        requisition = self.create_requisition(
            items=[
                PurchaseRequisitionItem(self.ingredient_1.id, 1, "First"),
                PurchaseRequisitionItem(self.ingredient_2.id, 2, "Second"),
            ]
        )

        model = DjangoPurchaseRequisition.objects.get(id=requisition.id)
        self.assertEqual(model.business_id, self.business_1.id)
        self.assertEqual(model.requested_by_id, self.user_1.id)
        self.assertEqual(model.items.count(), 2)
        self.assertEqual([item.ingredient_id for item in requisition.items], [
            self.ingredient_1.id,
            self.ingredient_2.id,
        ])

    def test_get_by_id_for_business_loads_complete_aggregate(self) -> None:
        requisition = self.create_requisition(
            items=[
                PurchaseRequisitionItem(self.ingredient_1.id, 1, "First"),
                PurchaseRequisitionItem(self.ingredient_2.id, 2, "Second"),
            ]
        )

        result = self.repository.get_by_id_for_business(
            requisition.id,
            self.business_1.id,
        )

        self.assertIsNotNone(result)
        self.assertEqual(result.reason, requisition.reason)
        self.assertEqual(
            [(item.ingredient_id, item.quantity, item.note) for item in result.items],
            [
                (self.ingredient_1.id, 1, "First"),
                (self.ingredient_2.id, 2, "Second"),
            ],
        )

    def test_get_by_id_for_business_hides_other_business_requisition(self) -> None:
        requisition = self.create_requisition()

        self.assertIsNone(self.repository.get_by_id_for_business(
            requisition.id,
            self.business_2.id,
        ))

    def test_list_is_tenant_scoped_and_supports_filters(self) -> None:
        draft = self.create_requisition(reason="Draft")
        submitted = self.create_requisition(
            status=RequisitionStatus.SUBMITTED,
            requested_by_id=self.user_2.id,
            reason="Submitted",
        )
        self.create_requisition(
            business_id=self.business_2.id,
            reason="Other business",
            items=[PurchaseRequisitionItem(self.other_ingredient.id, 1)],
        )

        self.assertEqual(
            [item.id for item in self.repository.list(self.business_1.id)],
            [draft.id, submitted.id],
        )
        self.assertEqual(
            [item.id for item in self.repository.list(
                self.business_1.id,
                status=RequisitionStatus.SUBMITTED,
            )],
            [submitted.id],
        )
        self.assertEqual(
            [item.id for item in self.repository.list(
                self.business_1.id,
                requested_by_id=self.user_2.id,
            )],
            [submitted.id],
        )

    def test_save_existing_updates_root_and_replaces_item_collection(self) -> None:
        requisition = self.create_requisition(
            items=[PurchaseRequisitionItem(self.ingredient_1.id, 1, "Old")]
        )
        stale_item_id = DjangoPurchaseRequisitionItem.objects.get(
            requisition_id=requisition.id,
        ).id
        requisition.requested_by_id = self.user_2.id
        requisition.status = RequisitionStatus.SUBMITTED
        requisition.reason = "Updated reason"
        requisition.items = [
            PurchaseRequisitionItem(self.ingredient_2.id, 3, "Replacement"),
            PurchaseRequisitionItem(self.ingredient_1.id, 4, "Added back"),
        ]

        result = self.repository.save(requisition)
        model = DjangoPurchaseRequisition.objects.get(id=requisition.id)
        items = list(model.items.order_by("id"))

        self.assertEqual(result.status, RequisitionStatus.SUBMITTED)
        self.assertEqual(model.requested_by_id, self.user_2.id)
        self.assertEqual(model.reason, "Updated reason")
        self.assertFalse(DjangoPurchaseRequisitionItem.objects.filter(
            id=stale_item_id,
        ).exists())
        self.assertEqual(
            [(item.ingredient_id, item.quantity, item.note) for item in items],
            [
                (self.ingredient_2.id, 3, "Replacement"),
                (self.ingredient_1.id, 4, "Added back"),
            ],
        )

    def test_save_preserves_business_id(self) -> None:
        requisition = self.create_requisition()
        requisition.reason = "Updated"

        self.repository.save(requisition)

        self.assertEqual(
            DjangoPurchaseRequisition.objects.get(id=requisition.id).business_id,
            self.business_1.id,
        )

    def test_save_rejects_cross_business_update(self) -> None:
        requisition = self.create_requisition()
        malicious_requisition = PurchaseRequisition(
            id=requisition.id,
            business_id=self.business_2.id,
            requested_by_id=self.user_2.id,
            reason="Moved",
            items=[PurchaseRequisitionItem(self.other_ingredient.id, 1)],
        )

        with self.assertRaises(ValueError):
            self.repository.save(malicious_requisition)

        model = DjangoPurchaseRequisition.objects.get(id=requisition.id)
        self.assertEqual(model.business_id, self.business_1.id)
        self.assertEqual(model.reason, requisition.reason)

    def test_save_rejects_other_business_ingredient_without_partial_writes(self) -> None:
        requisition = self.create_requisition()
        original_reason = requisition.reason
        original_item_count = DjangoPurchaseRequisitionItem.objects.filter(
            requisition_id=requisition.id,
        ).count()
        requisition.reason = "Should not persist"
        requisition.items = [
            PurchaseRequisitionItem(self.ingredient_1.id, 2),
            PurchaseRequisitionItem(self.other_ingredient.id, 3),
        ]

        with self.assertRaises(ValueError):
            self.repository.save(requisition)

        model = DjangoPurchaseRequisition.objects.get(id=requisition.id)
        self.assertEqual(model.reason, original_reason)
        self.assertEqual(model.items.count(), original_item_count)

    def test_save_accepts_ingredient_from_same_business(self) -> None:
        requisition = self.create_requisition(
            items=[PurchaseRequisitionItem(self.ingredient_2.id, 2, "Valid")]
        )

        self.assertEqual(requisition.items[0].ingredient_id, self.ingredient_2.id)


class SupplierAPITests(APITestCase):
    endpoint = "/api/purchase/suppliers/"

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            email="owner@example.com",
            password="password",
            name="Owner",
            number="1001",
        )
        self.other_user = User.objects.create_user(
            email="other@example.com",
            password="password",
            name="Other Owner",
            number="1002",
        )

        self.business = Business.objects.create(name="Business One")
        self.other_business = Business.objects.create(name="Business Two")

        self.role = Role.objects.create(
            business=self.business,
            name="Owner",
            code=RoleCode.OWNER,
            is_system=True,
        )
        self.other_role = Role.objects.create(
            business=self.other_business,
            name="Owner",
            code=RoleCode.OWNER,
            is_system=True,
        )

        Membership.objects.create(
            user=self.user,
            business=self.business,
            role=self.role,
            is_active=True,
        )
        Membership.objects.create(
            user=self.other_user,
            business=self.other_business,
            role=self.other_role,
            is_active=True,
        )
        RBACInitializer.initialize(self.business)
        RBACInitializer.initialize(self.other_business)

        self.client.force_authenticate(self.user)

    def detail_endpoint(self, supplier_id: int) -> str:
        return f"{self.endpoint}{supplier_id}/"

    def create_supplier(
        self,
        *,
        business: Business | None = None,
        name: str = "Test Supplier",
        is_active: bool = True,
    ) -> DjangoSupplier:
        return DjangoSupplier.objects.create(
            business=business or self.business,
            name=name,
            is_active=is_active,
        )

    def test_authenticated_user_can_create_supplier(self) -> None:
        response = self.client.post(
            self.endpoint,
            {
                "name": "Created Supplier",
                "phone": "123",
                "email": "supplier@example.com",
                "address": "Address",
                "tax_number": "TAX-1",
                "notes": "Notes",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["name"], "Created Supplier")

    def test_supplier_creation_requires_supplier_permission(self) -> None:
        RolePermission.objects.filter(
            role=self.role,
            permission__code=PermissionCode.PURCHASE_SUPPLIER_MANAGE.value,
        ).delete()

        response = self.client.post(
            self.endpoint,
            {"name": "Unauthorized Supplier"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(
            DjangoSupplier.objects.filter(
                business=self.business,
                name="Unauthorized Supplier",
            ).exists()
        )

    def test_business_id_cannot_be_supplied_by_client_to_create(self) -> None:
        response = self.client.post(
            self.endpoint,
            {
                "business_id": self.other_business.id,
                "name": "Spoofed Supplier",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["business_id"], self.business.id)

    def test_created_supplier_belongs_to_current_business(self) -> None:
        response = self.client.post(
            self.endpoint,
            {"name": "Current Business Supplier"},
            format="json",
        )

        supplier = DjangoSupplier.objects.get(id=response.data["id"])

        self.assertEqual(supplier.business_id, self.business.id)

    def test_user_can_list_only_suppliers_belonging_to_current_business(self) -> None:
        supplier = self.create_supplier(name="Visible Supplier")
        self.create_supplier(
            business=self.other_business,
            name="Hidden Supplier",
        )

        response = self.client.get(self.endpoint)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data], [supplier.id])

    def test_search_is_scoped_to_current_business(self) -> None:
        supplier = self.create_supplier(name="Scoped Match")
        self.create_supplier(
            business=self.other_business,
            name="Scoped Match",
        )

        response = self.client.get(
            self.endpoint,
            {"search": "Scoped"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data], [supplier.id])

    def test_user_can_retrieve_supplier_belonging_to_current_business(self) -> None:
        supplier = self.create_supplier(name="Visible Supplier")

        response = self.client.get(self.detail_endpoint(supplier.id))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], supplier.id)

    def test_user_cannot_retrieve_supplier_belonging_to_another_business(self) -> None:
        supplier = self.create_supplier(
            business=self.other_business,
            name="Hidden Supplier",
        )

        response = self.client.get(self.detail_endpoint(supplier.id))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_user_can_update_supplier_belonging_to_current_business(self) -> None:
        supplier = self.create_supplier(name="Original Supplier")

        response = self.client.put(
            self.detail_endpoint(supplier.id),
            {
                "name": "Updated Supplier",
                "phone": "123",
                "email": "updated@example.com",
                "address": "Updated Address",
                "tax_number": "TAX-2",
                "notes": "Updated Notes",
                "is_active": False,
            },
            format="json",
        )

        supplier.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(supplier.name, "Updated Supplier")
        self.assertFalse(supplier.is_active)

    def test_supplier_update_requires_supplier_permission(self) -> None:
        supplier = self.create_supplier(name="Original Supplier")
        RolePermission.objects.filter(
            role=self.role,
            permission__code=PermissionCode.PURCHASE_SUPPLIER_MANAGE.value,
        ).delete()

        response = self.client.put(
            self.detail_endpoint(supplier.id),
            {"name": "Unauthorized Update", "is_active": False},
            format="json",
        )

        supplier.refresh_from_db()
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(supplier.name, "Original Supplier")
        self.assertTrue(supplier.is_active)

    def test_user_cannot_update_supplier_belonging_to_another_business(self) -> None:
        supplier = self.create_supplier(
            business=self.other_business,
            name="Hidden Supplier",
        )

        response = self.client.put(
            self.detail_endpoint(supplier.id),
            {
                "name": "Updated Supplier",
                "is_active": True,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_client_cannot_move_supplier_to_another_business(self) -> None:
        supplier = self.create_supplier(name="Original Supplier")

        response = self.client.put(
            self.detail_endpoint(supplier.id),
            {
                "business_id": self.other_business.id,
                "name": "Updated Supplier",
                "is_active": True,
            },
            format="json",
        )

        supplier.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["business_id"], self.business.id)
        self.assertEqual(supplier.business_id, self.business.id)

    def test_duplicate_supplier_name_is_rejected_only_within_same_business(self) -> None:
        self.create_supplier(name="Duplicate Supplier")

        response = self.client.post(
            self.endpoint,
            {"name": "Duplicate Supplier"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_same_supplier_name_is_allowed_in_another_business(self) -> None:
        self.create_supplier(name="Shared Supplier")
        self.client.force_authenticate(self.other_user)

        response = self.client.post(
            self.endpoint,
            {"name": "Shared Supplier"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["business_id"], self.other_business.id)

    def test_is_active_filtering_works(self) -> None:
        active_supplier = self.create_supplier(
            name="Active Supplier",
            is_active=True,
        )
        self.create_supplier(
            name="Inactive Supplier",
            is_active=False,
        )

        response = self.client.get(
            self.endpoint,
            {"is_active": "true"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["id"] for item in response.data],
            [active_supplier.id],
        )

    def test_unauthenticated_access_is_rejected(self) -> None:
        self.client.force_authenticate(user=None)

        response = self.client.get(self.endpoint)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class SupplierTenantContextArchitectureTests(TestCase):
    def test_supplier_endpoints_use_dto_only_tenant_context(self) -> None:
        from accounts.views import ApplicationTenantAPIView, TenantAPIView
        from purchase.presentation.api.views import supplier as supplier_views

        endpoint_classes = (
            supplier_views.SupplierListCreateAPIView,
            supplier_views.SupplierDetailAPIView,
        )
        for endpoint_class in endpoint_classes:
            self.assertTrue(issubclass(endpoint_class, ApplicationTenantAPIView))
            self.assertFalse(issubclass(endpoint_class, TenantAPIView))

        source = inspect.getsource(supplier_views)
        self.assertNotIn("request.business.", source)
        self.assertNotIn("request.membership.", source)
        self.assertNotIn("request.role.", source)

    def test_purchase_permission_helper_accepts_server_resolved_tenant_dto(self) -> None:
        from types import SimpleNamespace
        from purchase.presentation.api.permissions import _purchase_permissions

        context = SimpleNamespace(
            user_id=7,
            business_id=11,
            permissions=("purchase.view", "purchase.supplier.manage"),
        )
        request = SimpleNamespace(
            user=SimpleNamespace(id=7),
            tenant_context=context,
            business_id=11,
            permissions=list(context.permissions),
        )

        self.assertEqual(_purchase_permissions(request), list(context.permissions))

    def test_purchase_permission_helper_rejects_mismatched_tenant_dto(self) -> None:
        from types import SimpleNamespace
        from rest_framework.exceptions import PermissionDenied
        from purchase.presentation.api.permissions import _purchase_permissions

        context = SimpleNamespace(
            user_id=7,
            business_id=11,
            permissions=("purchase.view",),
        )
        request = SimpleNamespace(
            user=SimpleNamespace(id=7),
            tenant_context=context,
            business_id=12,
            permissions=["purchase.view"],
        )

        with self.assertRaises(PermissionDenied):
            _purchase_permissions(request)


class PurchaseOrderTenantContextArchitectureTests(TestCase):
    def test_purchase_order_endpoints_use_dto_only_tenant_context(self) -> None:
        from accounts.views import ApplicationTenantAPIView, TenantAPIView
        from purchase.presentation.api.views import purchase_order as purchase_order_views

        endpoint_classes = (
            purchase_order_views.PurchaseOrderListCreateAPIView,
            purchase_order_views.PurchaseOrderDetailAPIView,
            purchase_order_views.PurchaseOrderSendAPIView,
            purchase_order_views.PurchaseOrderCancelAPIView,
        )
        for endpoint_class in endpoint_classes:
            self.assertTrue(issubclass(endpoint_class, ApplicationTenantAPIView))
            self.assertFalse(issubclass(endpoint_class, TenantAPIView))

        source = inspect.getsource(purchase_order_views)
        self.assertNotRegex(source, r"request\.business\b")
        self.assertNotRegex(source, r"request\.membership\b")
        self.assertNotRegex(source, r"request\.role\b")



class RequisitionTenantContextArchitectureTests(TestCase):
    def test_requisition_endpoints_use_dto_only_tenant_context(self) -> None:
        from accounts.views import ApplicationTenantAPIView, TenantAPIView
        from purchase.presentation.api.views import requisition as requisition_views

        endpoint_classes = (
            requisition_views.RequisitionListCreateAPIView,
            requisition_views.RequisitionDetailAPIView,
            requisition_views.RequisitionSubmitAPIView,
            requisition_views.RequisitionApproveAPIView,
            requisition_views.RequisitionRejectAPIView,
            requisition_views.RequisitionDecisionHistoryAPIView,
            requisition_views.RequisitionOrderSummaryAPIView,
        )
        for endpoint_class in endpoint_classes:
            self.assertTrue(issubclass(endpoint_class, ApplicationTenantAPIView))
            self.assertFalse(issubclass(endpoint_class, TenantAPIView))

        source = inspect.getsource(requisition_views)
        self.assertNotRegex(source, r"request\.business\b")
        self.assertNotRegex(source, r"request\.membership\b")
        self.assertNotRegex(source, r"request\.role\b")


class DjangoPurchaseOrderRepositoryTests(TestCase):
    def setUp(self) -> None:
        self.business_1 = Business.objects.create(name="Business One")
        self.business_2 = Business.objects.create(name="Business Two")
        self.user_1 = User.objects.create_user(
            email="po-requester@example.com",
            password="password",
            name="PO Requester",
            number="4001",
        )
        self.user_2 = User.objects.create_user(
            email="other-po-requester@example.com",
            password="password",
            name="Other PO Requester",
            number="4002",
        )
        self.supplier_1 = DjangoSupplier.objects.create(
            business=self.business_1,
            name="Supplier One",
        )
        self.supplier_2 = DjangoSupplier.objects.create(
            business=self.business_2,
            name="Supplier Two",
        )
        self.ingredient_1 = Ingredient.objects.create(
            business=self.business_1,
            name="Ingredient One",
            unit=Ingredient.Unit.KG,
        )
        self.ingredient_2 = Ingredient.objects.create(
            business=self.business_1,
            name="Ingredient Two",
            unit=Ingredient.Unit.KG,
        )
        self.other_ingredient = Ingredient.objects.create(
            business=self.business_2,
            name="Other Ingredient",
            unit=Ingredient.Unit.KG,
        )
        self.repository = DjangoPurchaseOrderRepository()

    def create_order(
        self,
        *,
        business_id: int | None = None,
        supplier_id: int | None = None,
        requisition_id: int | None = None,
        order_date: date = date(2026, 9, 7),
        status: PurchaseOrderStatus = PurchaseOrderStatus.DRAFT,
        items: list[PurchaseOrderItem] | None = None,
    ) -> PurchaseOrder:
        return self.repository.save(
            PurchaseOrder(
                id=None,
                business_id=business_id or self.business_1.id,
                supplier_id=supplier_id or self.supplier_1.id,
                requisition_id=requisition_id,
                order_date=order_date,
                status=status,
                items=items
                or [
                    PurchaseOrderItem(
                        self.ingredient_1.id,
                        Decimal("2"),
                        Decimal("3"),
                    )
                ],
            )
        )

    def test_create_and_get_hydrates_order_and_items(self) -> None:
        order = self.create_order(
            items=[
                PurchaseOrderItem(self.ingredient_1.id, Decimal("2"), Decimal("3")),
                PurchaseOrderItem(self.ingredient_2.id, Decimal("1"), Decimal("4")),
            ]
        )

        result = self.repository.get_by_id_for_business(
            order.id,
            self.business_1.id,
        )

        self.assertIsNotNone(result)
        self.assertEqual(result.business_id, self.business_1.id)
        self.assertEqual(len(result.items), 2)
        self.assertEqual(result.total_amount(), Decimal("10"))

    def test_get_from_other_business_returns_none(self) -> None:
        order = self.create_order()

        self.assertIsNone(
            self.repository.get_by_id_for_business(order.id, self.business_2.id)
        )

    def test_list_is_tenant_scoped_and_supports_filters(self) -> None:
        requisition = DjangoPurchaseRequisition.objects.create(
            business=self.business_1,
            requested_by=self.user_1,
            status=DjangoPurchaseRequisition.Status.APPROVED,
        )
        draft = self.create_order(requisition_id=requisition.id)
        sent = self.create_order(
            supplier_id=self.supplier_1.id,
            order_date=date(2026, 9, 8),
            status=PurchaseOrderStatus.SENT,
        )
        other = self.create_order(
            business_id=self.business_2.id,
            supplier_id=self.supplier_2.id,
            items=[PurchaseOrderItem(self.other_ingredient.id, Decimal("1"), Decimal("1"))],
        )

        self.assertEqual(
            [order.id for order in self.repository.list(self.business_1.id)],
            [draft.id, sent.id],
        )
        self.assertEqual(
            [order.id for order in self.repository.list(
                self.business_1.id,
                status=PurchaseOrderStatus.SENT,
            )],
            [sent.id],
        )
        self.assertEqual(
            [order.id for order in self.repository.list(
                self.business_1.id,
                supplier_id=self.supplier_1.id,
            )],
            [draft.id, sent.id],
        )
        self.assertEqual(
            [order.id for order in self.repository.list(
                self.business_1.id,
                requisition_id=requisition.id,
            )],
            [draft.id],
        )
        self.assertEqual(
            [order.id for order in self.repository.list(
                self.business_1.id,
                order_date_from=date(2026, 9, 8),
                order_date_to=date(2026, 9, 8),
            )],
            [sent.id],
        )
        self.assertNotIn(other.id, [order.id for order in self.repository.list(self.business_1.id)])

    def test_update_synchronizes_stale_new_and_duplicate_items(self) -> None:
        order = self.create_order()
        stale_item_id = DjangoPurchaseOrderItem.objects.get(
            purchase_order_id=order.id,
        ).id
        order.items = [
            PurchaseOrderItem(self.ingredient_2.id, Decimal("4"), Decimal("5")),
            PurchaseOrderItem(self.ingredient_2.id, Decimal("6"), Decimal("7")),
        ]

        result = self.repository.save(order)
        item_models = list(
            DjangoPurchaseOrderItem.objects.filter(
                purchase_order_id=order.id,
            ).order_by("id")
        )

        self.assertEqual(len(item_models), 2)
        self.assertFalse(
            DjangoPurchaseOrderItem.objects.filter(id=stale_item_id).exists()
        )
        self.assertEqual(
            [(item.ingredient_id, item.quantity, item.unit_price) for item in result.items],
            [
                (self.ingredient_2.id, Decimal("4"), Decimal("5")),
                (self.ingredient_2.id, Decimal("6"), Decimal("7")),
            ],
        )

    def test_received_purchase_order_terms_and_lines_are_immutable(self) -> None:
        order = self.create_order(status=PurchaseOrderStatus.RECEIVED)
        order.items[0].quantity = Decimal("999")
        with self.assertRaisesRegex(ValueError, "cannot be changed after it is sent"):
            self.repository.save(order)

    def test_cancelled_purchase_order_cannot_be_reopened(self) -> None:
        order = self.create_order(status=PurchaseOrderStatus.CANCELLED)
        order.status = PurchaseOrderStatus.DRAFT
        with self.assertRaisesRegex(ValueError, "transition is not allowed"):
            self.repository.save(order)

    def test_stale_sent_order_cannot_cancel_after_receipt_commits_received(self) -> None:
        order = self.create_order(status=PurchaseOrderStatus.SENT)
        stale_order = self.repository.get_by_id_for_business(
            order.id,
            self.business_1.id,
        )
        current_order = self.repository.get_by_id_for_business_for_update(
            order.id,
            self.business_1.id,
        )
        current_order.mark_received()
        self.repository.save(current_order)

        stale_order.cancel()
        with self.assertRaises(ValueError):
            self.repository.save(stale_order)

        persisted = self.repository.get_by_id_for_business(
            order.id,
            self.business_1.id,
        )
        self.assertEqual(persisted.status, PurchaseOrderStatus.RECEIVED)

    def test_stale_draft_order_cannot_be_sent_after_cancellation_commits(self) -> None:
        order = self.create_order()
        stale_order = self.repository.get_by_id_for_business(
            order.id,
            self.business_1.id,
        )
        current_order = self.repository.get_by_id_for_business_for_update(
            order.id,
            self.business_1.id,
        )
        current_order.cancel()
        self.repository.save(current_order)

        stale_order.send()
        with self.assertRaises(ValueError):
            self.repository.save(stale_order)

        persisted = self.repository.get_by_id_for_business(
            order.id,
            self.business_1.id,
        )
        self.assertEqual(persisted.status, PurchaseOrderStatus.CANCELLED)

    def test_stale_draft_order_cannot_update_after_it_is_sent(self) -> None:
        order = self.create_order()
        stale_order = self.repository.get_by_id_for_business(
            order.id,
            self.business_1.id,
        )
        current_order = self.repository.get_by_id_for_business_for_update(
            order.id,
            self.business_1.id,
        )
        current_order.send()
        self.repository.save(current_order)

        stale_order.items[0].quantity = Decimal("9")
        with self.assertRaises(ValueError):
            self.repository.save(stale_order)

        persisted = self.repository.get_by_id_for_business(
            order.id,
            self.business_1.id,
        )
        self.assertEqual(persisted.status, PurchaseOrderStatus.SENT)
        self.assertEqual(persisted.items[0].quantity, Decimal("2"))

    def test_stale_draft_terms_cannot_overwrite_a_newer_draft_save(self) -> None:
        order = self.create_order()
        stale_order = self.repository.get_by_id_for_business(
            order.id,
            self.business_1.id,
        )
        later = timezone.now() + timedelta(seconds=1)
        DjangoPurchaseOrder.objects.filter(id=order.id).update(updated_at=later)

        stale_order.items[0].quantity = Decimal("9")
        with self.assertRaisesRegex(ValueError, "changed after it was loaded"):
            self.repository.save(stale_order)

        persisted = self.repository.get_by_id_for_business(
            order.id,
            self.business_1.id,
        )
        self.assertEqual(persisted.items[0].quantity, Decimal("2"))

    def test_existing_order_save_locks_tenant_scoped_root_before_revalidation(self) -> None:
        source = inspect.getsource(DjangoPurchaseOrderRepository.save)
        self.assertIn('select_for_update(\n                    of=("self",)', source)
        self.assertIn("business_id=purchase_order.business_id", source)
        self.assertLess(source.index("select_for_update"), source.index("allowed ="))

    def test_cross_business_supplier_is_rejected_without_persisting(self) -> None:
        with self.assertRaises(ValueError):
            self.create_order(supplier_id=self.supplier_2.id)

        self.assertEqual(DjangoPurchaseOrder.objects.count(), 0)

    def test_cross_business_requisition_is_rejected(self) -> None:
        requisition = DjangoPurchaseRequisition.objects.create(
            business=self.business_2,
            requested_by=self.user_2,
            status=DjangoPurchaseRequisition.Status.APPROVED,
        )

        with self.assertRaises(ValueError):
            self.create_order(requisition_id=requisition.id)

    def test_cross_business_ingredient_is_rejected_without_partial_write(self) -> None:
        with self.assertRaises(ValueError):
            self.create_order(
                items=[
                    PurchaseOrderItem(self.ingredient_1.id, Decimal("1"), Decimal("1")),
                    PurchaseOrderItem(self.other_ingredient.id, Decimal("1"), Decimal("1")),
                ]
            )

        self.assertEqual(DjangoPurchaseOrder.objects.count(), 0)

    def test_existing_order_from_other_business_cannot_be_mutated(self) -> None:
        order = self.create_order()
        malicious = PurchaseOrder(
            id=order.id,
            business_id=self.business_2.id,
            supplier_id=self.supplier_2.id,
            order_date=order.order_date,
            items=[
                PurchaseOrderItem(self.other_ingredient.id, Decimal("9"), Decimal("9")),
            ],
        )

        with self.assertRaises(ValueError):
            self.repository.save(malicious)

        persisted = DjangoPurchaseOrder.objects.get(id=order.id)
        self.assertEqual(persisted.business_id, self.business_1.id)
        self.assertEqual(persisted.items.count(), 1)


class PurchaseOrderAPITests(APITestCase):
    endpoint = "/api/purchase/purchase-orders/"

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            email="purchase-order-owner@example.com",
            password="password",
            name="Purchase Order Owner",
            number="5001",
        )
        self.other_user = User.objects.create_user(
            email="other-purchase-order-owner@example.com",
            password="password",
            name="Other Purchase Order Owner",
            number="5002",
        )
        self.business = Business.objects.create(name="PO Business")
        self.other_business = Business.objects.create(name="Other PO Business")
        self.role = Role.objects.create(
            business=self.business,
            name="Owner",
            code=RoleCode.OWNER,
            is_system=True,
        )
        self.other_role = Role.objects.create(
            business=self.other_business,
            name="Owner",
            code=RoleCode.OWNER,
            is_system=True,
        )
        Membership.objects.create(
            user=self.user,
            business=self.business,
            role=self.role,
            is_active=True,
        )
        Membership.objects.create(
            user=self.other_user,
            business=self.other_business,
            role=self.other_role,
            is_active=True,
        )
        RBACInitializer.initialize(self.business)
        RBACInitializer.initialize(self.other_business)
        self.supplier = DjangoSupplier.objects.create(
            business=self.business,
            name="PO Supplier",
        )
        self.other_supplier = DjangoSupplier.objects.create(
            business=self.other_business,
            name="Other Supplier",
        )
        self.ingredient = Ingredient.objects.create(
            business=self.business,
            name="PO Ingredient",
            unit=Ingredient.Unit.KG,
        )
        self.other_ingredient = Ingredient.objects.create(
            business=self.other_business,
            name="Other PO Ingredient",
            unit=Ingredient.Unit.KG,
        )
        self.client.force_authenticate(self.user)

    def detail_endpoint(self, purchase_order_id: int) -> str:
        return f"{self.endpoint}{purchase_order_id}/"

    def action_endpoint(self, purchase_order_id: int, action: str) -> str:
        return f"{self.detail_endpoint(purchase_order_id)}{action}/"

    def create_payload(self, **overrides: object) -> dict:
        payload = {
            "supplier_id": self.supplier.id,
            "order_date": "2026-09-07",
            "expected_date": "2026-09-14",
            "discount": "1.00",
            "tax": "2.00",
            "items": [
                {
                    "ingredient_id": self.ingredient.id,
                    "quantity": "2.000",
                    "unit_price": "3.00",
                    "purchase_unit": "kg",
                }
            ],
        }
        payload.update(overrides)
        return payload

    def create_order(self, **overrides: object):
        return self.client.post(
            self.endpoint,
            self.create_payload(**overrides),
            format="json",
        )

    def test_order_creation_permission_does_not_authorize_dispatch(self) -> None:
        manager = User.objects.create_user(
            email="purchase-manager@example.com",
            password="password",
            name="Purchase Manager",
            number="5010",
        )
        manager_role = Role.objects.get(
            business=self.business,
            code=RoleCode.MANAGER,
        )
        Membership.objects.create(
            user=manager,
            business=self.business,
            role=manager_role,
            is_active=True,
        )
        self.client.force_authenticate(manager)
        created = self.create_order()
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)

        response = self.client.post(
            self.action_endpoint(created.data["id"], "send"),
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def create_other_business_order(self) -> DjangoPurchaseOrder:
        return DjangoPurchaseOrder.objects.create(
            business=self.other_business,
            supplier=self.other_supplier,
            order_date=date(2026, 9, 7),
            status=DjangoPurchaseOrder.Status.DRAFT,
        )

    def test_create_purchase_order(self) -> None:
        response = self.create_order()

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["business_id"], self.business.id)
        self.assertEqual(response.data["status"], "draft")

    def test_create_purchase_order_requires_explicit_purchase_unit(self) -> None:
        payload = self.create_payload()
        del payload["items"][0]["purchase_unit"]

        response = self.client.post(self.endpoint, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_client_business_id_and_status_cannot_override_tenant_or_lifecycle(self) -> None:
        response = self.create_order(
            business_id=self.other_business.id,
            status="received",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["business_id"], self.business.id)
        self.assertEqual(response.data["status"], "draft")

    def test_list_purchase_orders(self) -> None:
        created = self.create_order()

        response = self.client.get(self.endpoint)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data], [created.data["id"]])

    def test_get_purchase_order(self) -> None:
        created = self.create_order()

        response = self.client.get(self.detail_endpoint(created.data["id"]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], created.data["id"])
        persisted_line = DjangoPurchaseOrderItem.objects.get(
            purchase_order_id=created.data["id"],
        )
        self.assertEqual(response.data["items"][0]["id"], persisted_line.id)

    def test_order_line_read_identity_distinguishes_duplicate_ingredients(self) -> None:
        created = self.create_order(items=[
            {
                "ingredient_id": self.ingredient.id,
                "quantity": "2.000",
                "unit_price": "3.00",
                "purchase_unit": "kg",
            },
            {
                "ingredient_id": self.ingredient.id,
                "quantity": "1.000",
                "unit_price": "4.00",
                "purchase_unit": "kg",
            },
        ])

        response = self.client.get(self.detail_endpoint(created.data["id"]))
        persisted_ids = list(
            DjangoPurchaseOrderItem.objects.filter(
                purchase_order_id=created.data["id"],
            ).order_by("id").values_list("id", flat=True)
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data["items"]], persisted_ids)
        self.assertEqual([item["ingredient_id"] for item in response.data["items"]], [self.ingredient.id] * 2)

    def test_update_draft_purchase_order(self) -> None:
        created = self.create_order()
        response = self.client.put(
            self.detail_endpoint(created.data["id"]),
            self.create_payload(
                items=[
                    {
                        "ingredient_id": self.ingredient.id,
                        "quantity": "4.000",
                        "unit_price": "5.00",
                        "purchase_unit": "kg",
                    }
                ],
                discount="2.00",
                tax="3.00",
            ),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["items"][0]["quantity"], "4.000")

    def test_update_draft_purchase_order_requires_update_permission(self) -> None:
        created = self.create_order()
        order = DjangoPurchaseOrder.objects.get(id=created.data["id"])
        original_quantity = order.items.get().quantity
        RolePermission.objects.filter(
            role=self.role,
            permission__code=PermissionCode.PURCHASE_ORDER_UPDATE.value,
        ).delete()

        response = self.client.put(
            self.detail_endpoint(order.id),
            self.create_payload(
                items=[{
                    "ingredient_id": self.ingredient.id,
                    "quantity": "4.000",
                    "unit_price": "5.00",
                    "purchase_unit": "kg",
                }],
            ),
            format="json",
        )

        order.refresh_from_db()
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(order.items.get().quantity, original_quantity)

    def test_cancel_purchase_order_requires_cancel_permission(self) -> None:
        created = self.create_order()
        order = DjangoPurchaseOrder.objects.get(id=created.data["id"])
        RolePermission.objects.filter(
            role=self.role,
            permission__code=PermissionCode.PURCHASE_ORDER_CANCEL.value,
        ).delete()

        response = self.client.post(
            self.action_endpoint(order.id, "cancel"),
            {},
            format="json",
        )

        order.refresh_from_db()
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(order.status, DjangoPurchaseOrder.Status.DRAFT)

    def test_send_purchase_order(self) -> None:
        created = self.create_order()

        response = self.client.post(
            self.action_endpoint(created.data["id"], "send"),
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "sent")

    def test_cancel_purchase_order(self) -> None:
        created = self.create_order()

        response = self.client.post(
            self.action_endpoint(created.data["id"], "cancel"),
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "cancelled")

    def test_invalid_send_transition_returns_bad_request(self) -> None:
        created = self.create_order()
        self.client.post(self.action_endpoint(created.data["id"], "send"), {})

        response = self.client.post(
            self.action_endpoint(created.data["id"], "send"),
            {},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_cancel_transition_returns_bad_request(self) -> None:
        order = DjangoPurchaseOrder.objects.create(
            business=self.business,
            supplier=self.supplier,
            order_date=date(2026, 9, 7),
            status=DjangoPurchaseOrder.Status.RECEIVED,
        )

        response = self.client.post(
            self.action_endpoint(order.id, "cancel"),
            {},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cross_business_detail_returns_not_found(self) -> None:
        order = self.create_other_business_order()

        response = self.client.get(self.detail_endpoint(order.id))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_cross_business_update_returns_not_found(self) -> None:
        order = self.create_other_business_order()

        response = self.client.put(
            self.detail_endpoint(order.id),
            self.create_payload(),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_cross_business_send_returns_not_found(self) -> None:
        order = self.create_other_business_order()

        response = self.client.post(self.action_endpoint(order.id, "send"), {})

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_cross_business_cancel_returns_not_found(self) -> None:
        order = self.create_other_business_order()

        response = self.client.post(self.action_endpoint(order.id, "cancel"), {})

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_unauthenticated_create_is_rejected(self) -> None:
        self.client.force_authenticate(user=None)

        response = self.client.post(self.endpoint, self.create_payload(), format="json")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unauthenticated_list_is_rejected(self) -> None:
        self.client.force_authenticate(user=None)

        response = self.client.get(self.endpoint)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_invalid_supplier_ownership_is_rejected(self) -> None:
        response = self.create_order(supplier_id=self.other_supplier.id)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invalid_requisition_ownership_is_rejected(self) -> None:
        requisition = DjangoPurchaseRequisition.objects.create(
            business=self.other_business,
            requested_by=self.other_user,
            status=DjangoPurchaseRequisition.Status.APPROVED,
        )

        response = self.create_order(requisition_id=requisition.id)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_filters_are_forwarded(self) -> None:
        requisition = DjangoPurchaseRequisition.objects.create(
            business=self.business,
            requested_by=self.user,
            status=DjangoPurchaseRequisition.Status.APPROVED,
        )
        order = DjangoPurchaseOrder.objects.create(
            business=self.business,
            supplier=self.supplier,
            requisition=requisition,
            order_date=date(2026, 9, 7),
            status=DjangoPurchaseOrder.Status.SENT,
        )

        for query in (
            {"status": "sent"},
            {"supplier_id": str(self.supplier.id)},
            {"requisition_id": str(requisition.id)},
            {"order_date_from": "2026-09-07", "order_date_to": "2026-09-07"},
        ):
            response = self.client.get(self.endpoint, query)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual([item["id"] for item in response.data], [order.id])


class RequisitionAPITests(APITestCase):
    endpoint = "/api/purchase/requisitions/"

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            email="requester@example.com",
            password="password",
            name="Requester",
            number="3001",
        )
        self.other_user = User.objects.create_user(
            email="other-requester@example.com",
            password="password",
            name="Other Requester",
            number="3002",
        )
        self.business = Business.objects.create(name="Business One")
        self.other_business = Business.objects.create(name="Business Two")
        self.role = Role.objects.create(
            business=self.business,
            name="Owner",
            code=RoleCode.OWNER,
            is_system=True,
        )
        self.other_role = Role.objects.create(
            business=self.other_business,
            name="Owner",
            code=RoleCode.OWNER,
            is_system=True,
        )
        Membership.objects.create(
            user=self.user,
            business=self.business,
            role=self.role,
            is_active=True,
        )
        Membership.objects.create(
            user=self.other_user,
            business=self.other_business,
            role=self.other_role,
            is_active=True,
        )
        RBACInitializer.initialize(self.business)
        RBACInitializer.initialize(self.other_business)
        self.ingredient = Ingredient.objects.create(
            business=self.business,
            name="Flour",
            unit=Ingredient.Unit.KG,
        )
        self.other_ingredient = Ingredient.objects.create(
            business=self.other_business,
            name="Other Flour",
            unit=Ingredient.Unit.KG,
        )
        self.client.force_authenticate(self.user)

    def detail_endpoint(self, requisition_id: int) -> str:
        return f"{self.endpoint}{requisition_id}/"

    def action_endpoint(self, requisition_id: int, action: str) -> str:
        return f"{self.detail_endpoint(requisition_id)}{action}/"

    def decisions_endpoint(self, requisition_id: int) -> str:
        return f"{self.detail_endpoint(requisition_id)}decisions/"

    def create_requisition(self, **data: object):
        payload = {
            "reason": "Stock replenishment",
            "items": [
                {
                    "ingredient_id": self.ingredient.id,
                    "quantity": "2.000",
                    "note": "Needed",
                }
            ],
        }
        payload.update(data)
        return self.client.post(self.endpoint, payload, format="json")

    def submit_requisition(self, requisition_id: int) -> None:
        response = self.client.post(
            self.action_endpoint(requisition_id, "submit"),
            {},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def create_same_business_member(self) -> User:
        user = User.objects.create_user(
            email="same-business-requester@example.com",
            password="password",
            name="Same Business Requester",
            number="3011",
        )
        Membership.objects.create(
            user=user,
            business=self.business,
            role=self.role,
            is_active=True,
        )
        return user

    def test_create_requisition_uses_current_business_and_user(self) -> None:
        response = self.create_requisition(
            business_id=self.other_business.id,
            requested_by_id=self.other_user.id,
            status="approved",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["business_id"], self.business.id)
        self.assertEqual(response.data["requested_by_id"], self.user.id)
        self.assertEqual(response.data["status"], "draft")
        self.assertEqual(response.data["items"][0]["ingredient_id"], self.ingredient.id)

    def test_list_requisitions(self) -> None:
        created = self.create_requisition()
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)

        response = self.client.get(self.endpoint)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data], [created.data["id"]])

    def test_get_requisition(self) -> None:
        created = self.create_requisition()

        response = self.client.get(self.detail_endpoint(created.data["id"]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], created.data["id"])

    def _restrict_role_to_own_requisition_reads(self) -> None:
        RolePermission.objects.filter(
            role=self.role,
            permission__code=PermissionCode.PURCHASE_VIEW.value,
        ).delete()

    def test_own_read_permission_lists_only_requesters_requisitions(self) -> None:
        created = self.create_requisition()
        other_requester = self.create_same_business_member()
        other_requisition = DjangoPurchaseRequisition.objects.create(
            business=self.business,
            requested_by=other_requester,
            reason="Other requester's requisition",
        )
        self._restrict_role_to_own_requisition_reads()

        response = self.client.get(self.endpoint)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data], [created.data["id"]])
        self.assertNotIn(other_requisition.id, [item["id"] for item in response.data])

    def test_own_read_permission_hides_another_requesters_detail(self) -> None:
        other_requester = self.create_same_business_member()
        other_requisition = DjangoPurchaseRequisition.objects.create(
            business=self.business,
            requested_by=other_requester,
            reason="Other requester's requisition",
        )
        self._restrict_role_to_own_requisition_reads()

        response = self.client.get(self.detail_endpoint(other_requisition.id))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_own_read_permission_does_not_allow_cross_business_detail(self) -> None:
        foreign_requisition = DjangoPurchaseRequisition.objects.create(
            business=self.other_business,
            requested_by=self.user,
            reason="Foreign business requisition",
        )
        self._restrict_role_to_own_requisition_reads()

        response = self.client.get(self.detail_endpoint(foreign_requisition.id))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_requisition_list_requires_a_read_permission(self) -> None:
        self._restrict_role_to_own_requisition_reads()
        RolePermission.objects.filter(
            role=self.role,
            permission__code=PermissionCode.PURCHASE_REQUISITION_VIEW_OWN.value,
        ).delete()

        response = self.client.get(self.endpoint)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_business_get_returns_not_found(self) -> None:
        requisition = DjangoPurchaseRequisition.objects.create(
            business=self.other_business,
            requested_by=self.other_user,
            reason="Other business",
        )

        response = self.client.get(self.detail_endpoint(requisition.id))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_submit_requisition(self) -> None:
        created = self.create_requisition()

        response = self.client.post(
            self.action_endpoint(created.data["id"], "submit"),
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "submitted")

    def test_submit_ignores_client_claimed_requester_identity(self) -> None:
        created = self.create_requisition()
        other_member = self.create_same_business_member()
        self.client.force_authenticate(other_member)

        response = self.client.post(
            self.action_endpoint(created.data["id"], "submit"),
            {"requester_id": self.user.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        requisition = DjangoPurchaseRequisition.objects.get(id=created.data["id"])
        self.assertEqual(requisition.status, DjangoPurchaseRequisition.Status.DRAFT)

    def test_requisition_creation_requires_its_permission(self) -> None:
        permission = Permission.objects.get(
            code=PermissionCode.PURCHASE_REQUISITION_CREATE.value,
        )
        RolePermission.objects.filter(role=self.role, permission=permission).delete()

        response = self.create_requisition()

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_approve_requisition(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])
        approver = User.objects.create_user(
            email="approver@example.com",
            password="password",
            name="Approver",
            number="3010",
        )
        Membership.objects.create(
            user=approver,
            business=self.business,
            role=self.role,
            is_active=True,
        )
        self.client.force_authenticate(approver)

        response = self.client.post(
            self.action_endpoint(created.data["id"], "approve"),
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "approved")

    def test_approval_records_authenticated_actor_and_transition(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])
        approver = self.create_same_business_member()
        self.client.force_authenticate(approver)

        response = self.client.post(
            self.action_endpoint(created.data["id"], "approve"),
            {"actor_id": self.user.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        decision = PurchaseRequisitionDecision.objects.get(
            requisition_id=created.data["id"],
        )
        self.assertEqual(
            decision.decision,
            PurchaseRequisitionDecision.Decision.APPROVED,
        )
        self.assertEqual(decision.actor_id, approver.id)
        self.assertIsNotNone(decision.decided_at)
        self.assertEqual(
            decision.previous_status,
            DjangoPurchaseRequisition.Status.SUBMITTED,
        )
        self.assertEqual(
            decision.resulting_status,
            DjangoPurchaseRequisition.Status.APPROVED,
        )
        self.assertIsNone(decision.rejection_reason)

    def test_rejection_is_optional_and_preserves_requisition_reason(self) -> None:
        created = self.create_requisition(reason="Weekly stock replenishment")
        self.submit_requisition(created.data["id"])

        response = self.client.post(
            self.action_endpoint(created.data["id"], "reject"),
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        requisition = DjangoPurchaseRequisition.objects.get(id=created.data["id"])
        decision = PurchaseRequisitionDecision.objects.get(requisition=requisition)
        self.assertEqual(requisition.reason, "Weekly stock replenishment")
        self.assertEqual(
            decision.decision,
            PurchaseRequisitionDecision.Decision.REJECTED,
        )
        self.assertEqual(decision.actor_id, self.user.id)
        self.assertEqual(
            decision.previous_status,
            DjangoPurchaseRequisition.Status.SUBMITTED,
        )
        self.assertEqual(
            decision.resulting_status,
            DjangoPurchaseRequisition.Status.REJECTED,
        )
        self.assertIsNone(decision.rejection_reason)

    def test_rejection_persists_optional_reason_and_normalizes_blank(self) -> None:
        for index, submitted_reason, expected_reason in (
            (1, "  Insufficient stock  ", "Insufficient stock"),
            (2, " \t ", None),
            (3, None, None),
            (4, "", None),
        ):
            with self.subTest(index=index, reason=submitted_reason):
                created = self.create_requisition(reason=f"Request {index}")
                self.submit_requisition(created.data["id"])
                response = self.client.post(
                    self.action_endpoint(created.data["id"], "reject"),
                    {"reason": submitted_reason, "actor_id": self.other_user.id},
                    format="json",
                )
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                decision = PurchaseRequisitionDecision.objects.get(
                    requisition_id=created.data["id"],
                )
                self.assertEqual(decision.rejection_reason, expected_reason)
                self.assertEqual(decision.actor_id, self.user.id)
                history_response = self.client.get(
                    self.decisions_endpoint(created.data["id"])
                )
                self.assertEqual(
                    history_response.data[0]["rejection_reason"],
                    expected_reason,
                )

    def test_rejection_reason_validates_type_and_maximum_length(self) -> None:
        invalid_reasons = (
            ("non_string", 123),
            ("non_whitespace_over_limit", "x" * 2001),
            ("whitespace_over_limit", " " * 2001),
        )
        for case, reason in invalid_reasons:
            with self.subTest(case=case):
                created = self.create_requisition()
                self.submit_requisition(created.data["id"])
                response = self.client.post(
                    self.action_endpoint(created.data["id"], "reject"),
                    {"reason": reason},
                    format="json",
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(
                    DjangoPurchaseRequisition.objects.get(
                        id=created.data["id"],
                    ).status,
                    DjangoPurchaseRequisition.Status.SUBMITTED,
                )
                self.assertFalse(
                    PurchaseRequisitionDecision.objects.filter(
                        requisition_id=created.data["id"],
                    ).exists()
                )

    def test_repeated_decision_does_not_create_additional_history(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])
        approver = self.create_same_business_member()
        self.client.force_authenticate(approver)
        first = self.client.post(
            self.action_endpoint(created.data["id"], "approve"), {}, format="json"
        )
        second = self.client.post(
            self.action_endpoint(created.data["id"], "reject"), {}, format="json"
        )

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            PurchaseRequisitionDecision.objects.filter(
                requisition_id=created.data["id"],
            ).count(),
            1,
        )
        self.assertEqual(
            DjangoPurchaseRequisition.objects.get(id=created.data["id"]).status,
            DjangoPurchaseRequisition.Status.APPROVED,
        )

    def test_database_rejects_a_second_decision_record(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])
        approver = self.create_same_business_member()
        self.client.force_authenticate(approver)
        response = self.client.post(
            self.action_endpoint(created.data["id"], "approve"), {}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        requisition = DjangoPurchaseRequisition.objects.get(id=created.data["id"])

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PurchaseRequisitionDecision.objects.create(
                    requisition=requisition,
                    decision=PurchaseRequisitionDecision.Decision.REJECTED,
                    actor=approver,
                    previous_status=DjangoPurchaseRequisition.Status.SUBMITTED,
                    resulting_status=DjangoPurchaseRequisition.Status.REJECTED,
                )

    def test_decision_and_status_roll_back_together(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])
        approver = self.create_same_business_member()
        self.client.force_authenticate(approver)

        with patch.object(
            PurchaseRequisitionDecision,
            "save",
            side_effect=IntegrityError("simulated decision write failure"),
        ):
            with self.assertRaises(IntegrityError):
                self.client.post(
                    self.action_endpoint(created.data["id"], "approve"),
                    {},
                    format="json",
                )

        self.assertEqual(
            DjangoPurchaseRequisition.objects.get(id=created.data["id"]).status,
            DjangoPurchaseRequisition.Status.SUBMITTED,
        )
        self.assertFalse(
            PurchaseRequisitionDecision.objects.filter(
                requisition_id=created.data["id"],
            ).exists()
        )

    def test_decision_history_obeys_requisition_visibility(self) -> None:
        own = self.create_requisition()
        self.submit_requisition(own.data["id"])
        self.client.post(self.action_endpoint(own.data["id"], "reject"), {}, format="json")
        other_requester = self.create_same_business_member()
        other = DjangoPurchaseRequisition.objects.create(
            business=self.business,
            requested_by=other_requester,
            status=DjangoPurchaseRequisition.Status.REJECTED,
        )
        PurchaseRequisitionDecision.objects.create(
            requisition=other,
            decision=PurchaseRequisitionDecision.Decision.REJECTED,
            actor=self.user,
            previous_status=DjangoPurchaseRequisition.Status.SUBMITTED,
            resulting_status=DjangoPurchaseRequisition.Status.REJECTED,
        )
        broad_response = self.client.get(self.decisions_endpoint(other.id))
        self._restrict_role_to_own_requisition_reads()

        own_response = self.client.get(self.decisions_endpoint(own.data["id"]))
        other_response = self.client.get(self.decisions_endpoint(other.id))

        self.assertEqual(own_response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            set(own_response.data[0]),
            {
                "decision",
                "actor_id",
                "actor_name",
                "decided_at",
                "previous_status",
                "resulting_status",
                "rejection_reason",
            },
        )
        self.assertEqual(own_response.data[0]["actor_name"], self.user.name)
        self.assertEqual(own_response.data[0]["actor_id"], self.user.id)
        self.assertEqual(broad_response.status_code, status.HTTP_200_OK)
        self.assertEqual(other_response.status_code, status.HTTP_404_NOT_FOUND)

    def test_decision_history_requires_a_read_permission(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])
        self.client.post(
            self.action_endpoint(created.data["id"], "reject"), {}, format="json"
        )
        self._restrict_role_to_own_requisition_reads()
        RolePermission.objects.filter(
            role=self.role,
            permission__code=PermissionCode.PURCHASE_REQUISITION_VIEW_OWN.value,
        ).delete()

        response = self.client.get(self.decisions_endpoint(created.data["id"]))

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_decision_history_hides_cross_business_requisition(self) -> None:
        foreign = DjangoPurchaseRequisition.objects.create(
            business=self.other_business,
            requested_by=self.other_user,
            status=DjangoPurchaseRequisition.Status.REJECTED,
        )
        PurchaseRequisitionDecision.objects.create(
            requisition=foreign,
            decision=PurchaseRequisitionDecision.Decision.REJECTED,
            actor=self.other_user,
            previous_status=DjangoPurchaseRequisition.Status.SUBMITTED,
            resulting_status=DjangoPurchaseRequisition.Status.REJECTED,
        )

        response = self.client.get(self.decisions_endpoint(foreign.id))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_decision_history_is_read_only(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])
        self.client.post(
            self.action_endpoint(created.data["id"], "reject"), {}, format="json"
        )
        url = self.decisions_endpoint(created.data["id"])

        responses = [
            self.client.post(url, {"decision": "approved"}, format="json"),
            self.client.put(url, {"decision": "approved"}, format="json"),
            self.client.patch(url, {"decision": "approved"}, format="json"),
            self.client.delete(url),
        ]

        self.assertTrue(
            all(
                response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
                for response in responses
            )
        )
        self.assertEqual(
            PurchaseRequisitionDecision.objects.filter(
                requisition_id=created.data["id"],
            ).count(),
            1,
        )

    def test_approve_requisition_requires_approval_permission(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])
        approver = self.create_same_business_member()
        self.client.force_authenticate(approver)
        RolePermission.objects.filter(
            role=self.role,
            permission__code=PermissionCode.PURCHASE_REQUISITION_APPROVE.value,
        ).delete()

        response = self.client.post(
            self.action_endpoint(created.data["id"], "approve"),
            {},
            format="json",
        )

        requisition = DjangoPurchaseRequisition.objects.get(id=created.data["id"])
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(requisition.status, DjangoPurchaseRequisition.Status.SUBMITTED)

    def test_reject_requisition_requires_approval_permission(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])
        approver = self.create_same_business_member()
        self.client.force_authenticate(approver)
        RolePermission.objects.filter(
            role=self.role,
            permission__code=PermissionCode.PURCHASE_REQUISITION_APPROVE.value,
        ).delete()

        response = self.client.post(
            self.action_endpoint(created.data["id"], "reject"),
            {"reason": "Insufficient justification"},
            format="json",
        )

        requisition = DjangoPurchaseRequisition.objects.get(id=created.data["id"])
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(requisition.status, DjangoPurchaseRequisition.Status.SUBMITTED)

    def test_requester_cannot_approve_own_requisition(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])

        response = self.client.post(
            self.action_endpoint(created.data["id"], "approve"),
            {"approver_id": self.other_user.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("cannot approve their own", response.data["detail"])

    def test_reject_requisition(self) -> None:
        created = self.create_requisition()
        self.submit_requisition(created.data["id"])

        response = self.client.post(
            self.action_endpoint(created.data["id"], "reject"),
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "rejected")

    def test_invalid_lifecycle_transition_returns_bad_request(self) -> None:
        created = self.create_requisition()

        response = self.client.post(
            self.action_endpoint(created.data["id"], "approve"),
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unauthenticated_access_is_rejected(self) -> None:
        self.client.force_authenticate(user=None)

        response = self.client.get(self.endpoint)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class GoodsReceiptTenantContextArchitectureTests(TestCase):
    def test_goods_receipt_endpoints_use_dto_only_tenant_context(self) -> None:
        from accounts.views import ApplicationTenantAPIView, TenantAPIView
        from purchase.presentation.api.views import goods_receipt as goods_receipt_views

        endpoint_classes = (
            goods_receipt_views.GoodsReceiptListCreateAPIView,
            goods_receipt_views.GoodsReceiptDetailAPIView,
            goods_receipt_views.GoodsReceiptStockMovementTraceAPIView,
        )
        for endpoint_class in endpoint_classes:
            self.assertTrue(issubclass(endpoint_class, ApplicationTenantAPIView))
            self.assertFalse(issubclass(endpoint_class, TenantAPIView))

        source = inspect.getsource(goods_receipt_views)
        self.assertNotRegex(source, r"request\.business\b")
        self.assertNotRegex(source, r"request\.membership\b")
        self.assertNotRegex(source, r"request\.role\b")


class PurchaseInvoiceTenantContextArchitectureTests(TestCase):
    def test_purchase_invoice_endpoints_use_dto_only_tenant_context(self) -> None:
        from accounts.views import ApplicationTenantAPIView, TenantAPIView
        from purchase.presentation.api.views import purchase_invoice as invoice_views

        endpoint_classes = (
            invoice_views.PurchaseInvoiceEventListAPIView,
            invoice_views.PurchaseInvoiceListCreateAPIView,
            invoice_views.PurchaseInvoiceDetailAPIView,
            invoice_views.PurchaseInvoiceApproveAPIView,
            invoice_views.PurchaseInvoiceMatchAPIView,
            invoice_views.PurchaseInvoicePostAPIView,
            invoice_views.PurchaseInvoiceCancelAPIView,
        )
        for endpoint_class in endpoint_classes:
            self.assertTrue(issubclass(endpoint_class, ApplicationTenantAPIView))
            self.assertFalse(issubclass(endpoint_class, TenantAPIView))

        source = inspect.getsource(invoice_views)
        self.assertNotRegex(source, r"request\.business\b")
        self.assertNotRegex(source, r"request\.membership\b")
        self.assertNotRegex(source, r"request\.role\b")


class AccountsPayableTenantContextArchitectureTests(TestCase):
    def test_accounts_payable_endpoints_use_dto_only_tenant_context(self) -> None:
        from accounts.views import ApplicationTenantAPIView, TenantAPIView
        from purchase.presentation.api.views import accounts_payable as accounts_payable_views

        endpoint_classes = (
            accounts_payable_views.AccountsPayableListAPIView,
            accounts_payable_views.AccountsPayableDetailAPIView,
            accounts_payable_views.AccountsPayablePaymentEligibilityAPIView,
        )
        for endpoint_class in endpoint_classes:
            self.assertTrue(issubclass(endpoint_class, ApplicationTenantAPIView))
            self.assertFalse(issubclass(endpoint_class, TenantAPIView))

        source = inspect.getsource(accounts_payable_views)
        self.assertNotRegex(source, r"request\.business\b")
        self.assertNotRegex(source, r"request\.membership\b")
        self.assertNotRegex(source, r"request\.role\b")

class PaymentAllocationTenantContextArchitectureTests(TestCase):
    def test_payment_allocation_endpoints_use_dto_only_tenant_context(self) -> None:
        from accounts.views import ApplicationTenantAPIView, TenantAPIView
        from purchase.presentation.api.views import payment_allocation as allocation_views

        endpoint_classes = (
            allocation_views.PaymentAllocationListCreateAPIView,
            allocation_views.PaymentAllocationDetailAPIView,
        )
        for endpoint_class in endpoint_classes:
            self.assertTrue(issubclass(endpoint_class, ApplicationTenantAPIView))
            self.assertFalse(issubclass(endpoint_class, TenantAPIView))

        source = inspect.getsource(allocation_views)
        self.assertNotRegex(source, r"request\.business\b")
        self.assertNotRegex(source, r"request\.membership\b")
        self.assertNotRegex(source, r"request\.role\b")


class SupplierPaymentTenantContextArchitectureTests(TestCase):
    def test_supplier_payment_endpoints_use_dto_only_tenant_context(self) -> None:
        from accounts.views import ApplicationTenantAPIView, TenantAPIView
        from purchase.presentation.api.views import supplier_payment as supplier_payment_views

        endpoint_classes = (
            supplier_payment_views.SupplierPaymentListCreateAPIView,
            supplier_payment_views.SupplierPaymentDetailAPIView,
        )
        for endpoint_class in endpoint_classes:
            self.assertTrue(issubclass(endpoint_class, ApplicationTenantAPIView))
            self.assertFalse(issubclass(endpoint_class, TenantAPIView))

        source = inspect.getsource(supplier_payment_views)
        self.assertNotRegex(source, r"request\\.business\\b")
        self.assertNotRegex(source, r"request\\.membership\\b")
        self.assertNotRegex(source, r"request\\.role\\b")
