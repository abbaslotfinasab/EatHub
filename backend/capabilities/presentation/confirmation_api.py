from __future__ import annotations

import hashlib
import uuid

from django.http import Http404
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.tenant_context import BusinessAccessDenied, resolve_tenant_context
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.models import ConfirmationChallenge, IdempotencyRecord
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    ExecutionContext,
    TenantContext,
    payload_digest,
)


def _no_store(response):
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


def _error_status(exc: CapabilityError) -> int:
    if exc.code == "CONFIRMATION_EXPIRED":
        return 410
    if exc.code in {"PERMISSION_DENIED", "ACTOR_NOT_ALLOWED"}:
        return 403
    if exc.retryable or exc.code.endswith("_BACKEND_UNAVAILABLE"):
        return 503
    return 409


def _load_challenge(locator: str) -> ConfirmationChallenge:
    if not isinstance(locator, str) or not 32 <= len(locator) <= 256:
        raise Http404
    digest = hashlib.sha256(locator.encode("utf-8")).hexdigest()
    try:
        return ConfirmationChallenge.objects.get(locator_digest=digest)
    except ConfirmationChallenge.DoesNotExist as exc:
        raise Http404 from exc


def _trusted_context(*, request, challenge):
    # This endpoint intentionally supports restaurant-member operations only.
    # Table-session confirmation needs a separate authenticated table context.
    if challenge.table_session_id is not None:
        raise Http404
    if str(request.user.pk) != challenge.actor_id or not challenge.business_id:
        raise Http404
    try:
        tenant = resolve_tenant_context(
            user=request.user,
            business_id=challenge.business_id,
        )
    except BusinessAccessDenied as exc:
        raise Http404 from exc
    return (
        ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=str(request.user.pk),
            permissions=frozenset(tenant.permissions),
        ),
        TenantContext(business_id=str(tenant.business_id)),
    )


def _build_confirmation_dispatcher(capability_id: str):
    """Compose only the exact capability bound to the approved challenge."""
    from capabilities.django_composition import build_django_capability_dispatcher
    if capability_id == "orders.create_for_business":
        from products.capabilities.orders_create import build_restaurant_member_order_create_registry
        registry = build_restaurant_member_order_create_registry()
    elif capability_id == "orders.update":
        from products.capabilities.orders_update import build_restaurant_member_order_update_registry
        registry = build_restaurant_member_order_update_registry()
    elif capability_id == "orders.record_actual_consumption":
        from products.capabilities.orders_actual_consumption import build_restaurant_member_actual_consumption_registry
        registry = build_restaurant_member_actual_consumption_registry()
    elif capability_id == "orders.update_status":
        from products.capabilities.orders_update_status import build_restaurant_member_order_status_update_registry
        registry = build_restaurant_member_order_status_update_registry()
    elif capability_id == "orders.cancel":
        from products.capabilities.orders_cancel import build_restaurant_member_order_cancel_registry
        registry = build_restaurant_member_order_cancel_registry()
    elif capability_id == "orders.refund":
        from products.capabilities.orders_refund import build_restaurant_member_order_refund_registry
        registry = build_restaurant_member_order_refund_registry()
    elif capability_id == "businesses.update_profile":
        from accounts.capabilities.business_profile_update import build_business_profile_update_capability_registry
        registry = build_business_profile_update_capability_registry()
    elif capability_id == "employees.update_role":
        from accounts.capabilities.employee_role_update import build_employee_role_update_capability_registry
        registry = build_employee_role_update_capability_registry()
    elif capability_id == "employees.deactivate":
        from accounts.capabilities.employee_deactivation import build_employee_deactivation_capability_registry
        registry = build_employee_deactivation_capability_registry()
    elif capability_id in {"menus.create", "menus.update", "menus.delete", "menus.create_item", "menus.update_item", "menus.delete_item"}:
        from accounts.capabilities.business_menu_mutations import build_business_menu_mutation_capability_registry
        registry = build_business_menu_mutation_capability_registry()
    else:
        raise CapabilityError("CONFIRMATION_EXECUTION_UNSUPPORTED", "This confirmation cannot be executed through this endpoint.")
    return build_django_capability_dispatcher(registry=registry)


def _execute_approved_challenge(*, locator: str, challenge, actor, tenant):
    """Execute only the immutable server-stored payload under fresh trusted context."""
    supported_purposes = {
        ("orders.create_for_business", "1.0.0"): "restaurant_order_management",
        ("orders.update_status", "1.0.0"): "restaurant_order_management",
        ("orders.cancel", "1.0.0"): "restaurant_order_management",
        ("orders.refund", "1.0.0"): "restaurant_order_management",
        ("orders.update", "1.0.0"): "restaurant_order_management",
        ("orders.record_actual_consumption", "1.0.0"): "restaurant_order_management",
        ("businesses.update_profile", "1.0.0"): "business_profile_management",
        ("employees.update_role", "1.0.0"): "business_staff_management",
        ("employees.deactivate", "1.0.0"): "business_staff_management",
        ("menus.create", "1.0.0"): "business_menu_management",
        ("menus.update", "1.0.0"): "business_menu_management",
        ("menus.delete", "1.0.0"): "business_menu_management",
        ("menus.create_item", "1.0.0"): "business_menu_management",
        ("menus.update_item", "1.0.0"): "business_menu_management",
        ("menus.delete_item", "1.0.0"): "business_menu_management",
    }
    purpose = supported_purposes.get((challenge.capability_id, challenge.capability_version))
    if not isinstance(challenge.execution_payload, dict) or not challenge.idempotency_key or purpose is None:
        raise CapabilityError("CONFIRMATION_EXECUTION_UNSUPPORTED", "This confirmation cannot be executed through this endpoint.")
    from capabilities.confirmation_execution import DjangoConfirmationExecutor
    context = ExecutionContext(
        actor=actor, tenant=tenant, channel="mcp_confirmation",
        disclosure_purpose=purpose, request_id=uuid.uuid4().hex,
        correlation_id=uuid.uuid4().hex, idempotency_key=challenge.idempotency_key,
    )
    return DjangoConfirmationExecutor().execute(
        dispatcher=_build_confirmation_dispatcher(challenge.capability_id),
        locator=locator, capability_id=challenge.capability_id,
        version=challenge.capability_version, input_data=challenge.execution_payload,
        context=context,
    )


_COMPLETED_ORDER_STATUSES = frozenset({
    "pending", "confirmed", "preparing", "ready",
    "completed", "cancelled", "failed",
})


def _completed_business_profile_result(*, challenge, actor, tenant):
    """Read only the already-committed, allowlisted business-profile result."""
    payload = challenge.execution_payload
    if (
        challenge.capability_id != "businesses.update_profile"
        or challenge.capability_version != "1.0.0"
        or challenge.status != ConfirmationChallenge.Status.CONSUMED
        or challenge.actor_id != actor.actor_id
        or challenge.business_id != tenant.business_id
        or challenge.table_session_id is not None
        or challenge.approved_by_actor_id != actor.actor_id
        or challenge.approved_at is None
        or challenge.consumed_at is None
        or not isinstance(payload, dict)
        or not payload
        or not set(payload).issubset({"name", "number", "address"})
        or any(
            not isinstance(value, str)
            or len(value) > {"name": 255, "number": 20, "address": 2000}[field]
            or (field == "name" and not value.strip())
            for field, value in payload.items()
        )
        or not isinstance(challenge.idempotency_key, str)
        or not challenge.idempotency_key
    ):
        return None
    expected_key_digest = hashlib.sha256(
        challenge.idempotency_key.encode("utf-8")
    ).hexdigest()
    if (
        challenge.idempotency_digest != expected_key_digest
        or challenge.input_digest != payload_digest(payload)
    ):
        return None
    scope = (
        f"{challenge.capability_id}@{challenge.capability_version}:"
        f"{actor.actor_id}:{tenant.business_id}:no-session"
    )
    try:
        record = IdempotencyRecord.objects.get(scope=scope, key=challenge.idempotency_key)
    except IdempotencyRecord.DoesNotExist:
        return None
    if (
        record.completed_at is None
        or record.fingerprint != challenge.input_digest
        or not isinstance(record.result, dict)
        or set(record.result) != {"business_id", "updated"}
        or type(record.result.get("business_id")) is not int
        or record.result["business_id"] != int(tenant.business_id)
        or record.result.get("updated") is not True
    ):
        return None
    return {"business_id": record.result["business_id"], "updated": True}


def _completed_employee_role_update_result(*, challenge, actor, tenant):
    payload = challenge.execution_payload
    if (
        challenge.capability_id != "employees.update_role"
        or challenge.capability_version != "1.0.0"
        or challenge.status != ConfirmationChallenge.Status.CONSUMED
        or challenge.actor_id != actor.actor_id
        or challenge.business_id != tenant.business_id
        or challenge.table_session_id is not None
        or challenge.approved_by_actor_id != actor.actor_id
        or challenge.approved_at is None or challenge.consumed_at is None
        or not isinstance(payload, dict) or set(payload) != {"membership_id", "role_id"}
        or any(type(payload.get(field)) is not int or payload[field] < 1 for field in ("membership_id", "role_id"))
        or not isinstance(challenge.idempotency_key, str) or not challenge.idempotency_key
    ):
        return None
    expected = hashlib.sha256(challenge.idempotency_key.encode("utf-8")).hexdigest()
    if challenge.idempotency_digest != expected or challenge.input_digest != payload_digest(payload):
        return None
    scope = f"{challenge.capability_id}@{challenge.capability_version}:{actor.actor_id}:{tenant.business_id}:no-session"
    try:
        record = IdempotencyRecord.objects.get(scope=scope, key=challenge.idempotency_key)
    except IdempotencyRecord.DoesNotExist:
        return None
    if record.completed_at is None or record.fingerprint != challenge.input_digest or not isinstance(record.result, dict):
        return None
    if set(record.result) != {"membership_id", "updated"} or record.result.get("membership_id") != payload["membership_id"] or record.result.get("updated") is not True:
        return None
    return {"membership_id": payload["membership_id"], "updated": True}


def _completed_employee_deactivation_result(*, challenge, actor, tenant):
    payload = challenge.execution_payload
    snapshot = challenge.execution_context
    if (
        challenge.capability_id != "employees.deactivate"
        or challenge.capability_version != "1.0.0"
        or challenge.status != ConfirmationChallenge.Status.CONSUMED
        or challenge.actor_id != actor.actor_id
        or challenge.business_id != tenant.business_id
        or challenge.table_session_id is not None
        or challenge.approved_by_actor_id != actor.actor_id
        or challenge.approved_at is None or challenge.consumed_at is None
        or not isinstance(payload, dict) or set(payload) != {"membership_id"}
        or type(payload.get("membership_id")) is not int or payload["membership_id"] < 1
        or not isinstance(snapshot, dict)
        or set(snapshot) != {"expected_membership_active", "expected_current_role_id"}
        or snapshot.get("expected_membership_active") is not True
        or type(snapshot.get("expected_current_role_id")) is not int
        or snapshot["expected_current_role_id"] < 1
        or not isinstance(challenge.idempotency_key, str) or not challenge.idempotency_key
    ):
        return None
    expected = hashlib.sha256(challenge.idempotency_key.encode("utf-8")).hexdigest()
    if challenge.idempotency_digest != expected or challenge.input_digest != payload_digest(payload):
        return None
    scope = f"{challenge.capability_id}@{challenge.capability_version}:{actor.actor_id}:{tenant.business_id}:no-session"
    try:
        record = IdempotencyRecord.objects.get(scope=scope, key=challenge.idempotency_key)
    except IdempotencyRecord.DoesNotExist:
        return None
    if (
        record.completed_at is None or record.fingerprint != challenge.input_digest
        or not isinstance(record.result, dict)
        or set(record.result) != {"membership_id", "deactivated"}
        or record.result.get("membership_id") != payload["membership_id"]
        or record.result.get("deactivated") is not True
    ):
        return None
    return {"membership_id": payload["membership_id"], "deactivated": True}


def _completed_menu_mutation_result(*, challenge, actor, tenant):
    """Read back only a verified, committed menu mutation result."""
    from capabilities.confirmation import _canonical_execution_payload

    capability_id = challenge.capability_id
    version = challenge.capability_version
    payload = challenge.execution_payload
    expected_status = {
        "menus.create": "created",
        "menus.update": "updated",
        "menus.delete": "deleted",
        "menus.create_item": "created",
        "menus.update_item": "updated",
        "menus.delete_item": "deleted",
    }.get(capability_id)
    if (
        expected_status is None
        or version != "1.0.0"
        or challenge.status != ConfirmationChallenge.Status.CONSUMED
        or challenge.actor_id != actor.actor_id
        or challenge.business_id != tenant.business_id
        or challenge.table_session_id is not None
        or challenge.approved_by_actor_id != actor.actor_id
        or challenge.approved_at is None
        or challenge.consumed_at is None
        or not isinstance(payload, dict)
        or not isinstance(challenge.idempotency_key, str)
        or not challenge.idempotency_key
    ):
        return None
    try:
        canonical = _canonical_execution_payload(
            capability_id=capability_id, version=version, payload=payload,
        )
    except CapabilityError:
        return None
    if canonical != payload or challenge.input_digest != payload_digest(canonical):
        return None
    expected_key_digest = hashlib.sha256(challenge.idempotency_key.encode("utf-8")).hexdigest()
    if challenge.idempotency_digest != expected_key_digest:
        return None
    scope = f"{capability_id}@{version}:{actor.actor_id}:{tenant.business_id}:no-session"
    try:
        record = IdempotencyRecord.objects.get(scope=scope, key=challenge.idempotency_key)
    except IdempotencyRecord.DoesNotExist:
        return None
    if (
        record.completed_at is None
        or record.fingerprint != challenge.input_digest
        or not isinstance(record.result, dict)
        or set(record.result) != {"status", "id"}
        or record.result.get("status") != expected_status
        or type(record.result.get("id")) is not int
        or record.result["id"] < 1
    ):
        return None
    if capability_id in {"menus.delete", "menus.update"} and record.result["id"] != payload["menu_id"]:
        return None
    if capability_id in {"menus.delete_item", "menus.update_item"} and record.result["id"] != payload["item_id"]:
        return None
    return {"status": expected_status, "id": record.result["id"]}


def _completed_order_update_result(*, challenge, actor, tenant):
    """Read only a canonical, committed, tenant-scoped order update result."""
    from capabilities.confirmation import _canonical_execution_payload
    payload = challenge.execution_payload
    if (
        challenge.capability_id != "orders.update"
        or challenge.capability_version != "1.0.0"
        or challenge.status != ConfirmationChallenge.Status.CONSUMED
        or challenge.actor_id != actor.actor_id
        or challenge.business_id != tenant.business_id
        or challenge.table_session_id is not None
        or challenge.approved_by_actor_id != actor.actor_id
        or challenge.approved_at is None
        or challenge.consumed_at is None
        or not isinstance(payload, dict)
        or not isinstance(challenge.idempotency_key, str)
        or not challenge.idempotency_key
    ):
        return None
    try:
        canonical = _canonical_execution_payload(
            capability_id="orders.update",
            version=challenge.capability_version,
            payload=payload,
        )
    except (CapabilityError, TypeError, ValueError, KeyError):
        return None
    if canonical != payload or challenge.input_digest != payload_digest(canonical):
        return None
    expected_key_digest = hashlib.sha256(
        challenge.idempotency_key.encode("utf-8")
    ).hexdigest()
    if challenge.idempotency_digest != expected_key_digest:
        return None
    scope = (
        f"orders.update@1.0.0:{actor.actor_id}:{tenant.business_id}:no-session"
    )
    try:
        record = IdempotencyRecord.objects.get(
            scope=scope, key=challenge.idempotency_key,
        )
    except IdempotencyRecord.DoesNotExist:
        return None
    order_id = payload["order_id"]
    if (
        record.completed_at is None
        or record.fingerprint != challenge.input_digest
        or not isinstance(record.result, dict)
        or set(record.result) != {"id", "updated"}
        or type(record.result.get("id")) is not int
        or record.result["id"] != order_id
        or record.result.get("updated") is not True
    ):
        return None
    from products.models import Order
    if not Order.objects.filter(
        pk=order_id, business_id=tenant.business_id,
    ).exists():
        return None
    return {"id": order_id, "updated": True}




def _completed_actual_consumption_result(*, challenge, actor, tenant):
    """Read only the committed, tenant-scoped actual-consumption event."""
    from capabilities.confirmation import _canonical_execution_payload
    payload = challenge.execution_payload
    if (
        challenge.capability_id != "orders.record_actual_consumption"
        or challenge.capability_version != "1.0.0"
        or challenge.status != ConfirmationChallenge.Status.CONSUMED
        or challenge.actor_id != actor.actor_id
        or challenge.business_id != tenant.business_id
        or challenge.table_session_id is not None
        or challenge.approved_by_actor_id != actor.actor_id
        or challenge.approved_at is None
        or challenge.consumed_at is None
        or not isinstance(payload, dict)
        or not isinstance(challenge.idempotency_key, str)
        or not challenge.idempotency_key
    ):
        return None
    try:
        canonical = _canonical_execution_payload(
            capability_id="orders.record_actual_consumption",
            version=challenge.capability_version,
            payload=payload,
        )
    except (CapabilityError, TypeError, ValueError, KeyError):
        return None
    if canonical != payload:
        return None
    if challenge.input_digest != payload_digest(canonical):
        return None
    expected_key_digest = hashlib.sha256(challenge.idempotency_key.encode("utf-8")).hexdigest()
    if challenge.idempotency_digest != expected_key_digest:
        return None
    scope = (
        "orders.record_actual_consumption@1.0.0:"
        + actor.actor_id + ":" + tenant.business_id + ":no-session"
    )
    try:
        record = IdempotencyRecord.objects.get(
            scope=scope, key=challenge.idempotency_key,
        )
    except IdempotencyRecord.DoesNotExist:
        return None
    if (
        record.completed_at is None
        or record.fingerprint != challenge.input_digest
        or not isinstance(record.result, dict)
        or set(record.result) != {"id", "order_id", "line_count", "inventory_operation_id"}
        or type(record.result.get("id")) is not int
        or record.result["id"] < 1
        or record.result.get("order_id") != payload["order_id"]
        or type(record.result.get("line_count")) is not int
        or record.result["line_count"] != len(payload["lines"])
        or (
            record.result.get("inventory_operation_id") is not None
            and type(record.result.get("inventory_operation_id")) is not int
        )
    ):
        return None
    from products.models import OrderInventoryConsumption
    event = OrderInventoryConsumption.objects.filter(
        pk=record.result["id"],
        business_id=tenant.business_id,
        order_id=payload["order_id"],
        idempotency_key=challenge.idempotency_key,
    ).first()
    if (
        event is None
        or event.lines.count() != record.result["line_count"]
        or event.inventory_operation_id != record.result["inventory_operation_id"]
    ):
        return None
    return {
        "id": record.result["id"],
        "order_id": payload["order_id"],
        "line_count": record.result["line_count"],
        "inventory_operation_id": record.result["inventory_operation_id"],
    }


def _completed_order_refund_result(*, challenge, actor, tenant):
    """Return only a refund proven by the consumed challenge and immutable ledger rows."""
    payload = challenge.execution_payload
    if (
        challenge.capability_id != "orders.refund"
        or challenge.capability_version != "1.0.0"
        or challenge.status != ConfirmationChallenge.Status.CONSUMED
        or challenge.actor_id != actor.actor_id
        or challenge.business_id != tenant.business_id
        or challenge.table_session_id is not None
        or challenge.approved_by_actor_id != actor.actor_id
        or challenge.approved_at is None
        or challenge.consumed_at is None
        or not isinstance(payload, dict)
        or not {"order_id", "reason"}.issubset(payload)
        or not set(payload).issubset({"order_id", "reason", "reference", "confirm_external_refund"})
        or type(payload.get("order_id")) is not int
        or payload["order_id"] < 1
        or not isinstance(payload.get("reason"), str)
        or not payload["reason"].strip()
        or len(payload["reason"]) > 500
        or ("reference" in payload and (
            not isinstance(payload["reference"], str) or len(payload["reference"]) > 128
        ))
        or ("confirm_external_refund" in payload
            and type(payload["confirm_external_refund"]) is not bool)
        or not isinstance(challenge.idempotency_key, str)
        or not challenge.idempotency_key
    ):
        return None

    expected_key_digest = hashlib.sha256(challenge.idempotency_key.encode("utf-8")).hexdigest()
    if (
        challenge.idempotency_digest != expected_key_digest
        or challenge.input_digest != payload_digest(payload)
    ):
        return None

    scope = (
        f"{challenge.capability_id}@{challenge.capability_version}:"
        f"{actor.actor_id}:{tenant.business_id}:no-session"
    )
    try:
        record = IdempotencyRecord.objects.get(scope=scope, key=challenge.idempotency_key)
    except IdempotencyRecord.DoesNotExist:
        return None
    if (
        record.completed_at is None
        or record.fingerprint != challenge.input_digest
        or not isinstance(record.result, dict)
        or set(record.result) != {
            "refund_id", "order_id", "status", "payment_method", "amount",
            "amount_minor", "currency", "reference",
            "external_refund_confirmed", "original_payment_event_id",
        }
        or type(record.result.get("refund_id")) is not int
        or type(record.result.get("order_id")) is not int
        or record.result.get("order_id") != payload["order_id"]
        or record.result.get("status") != "refunded"
        or type(record.result.get("amount_minor")) is not int
        or record.result["amount_minor"] < 1
        or not isinstance(record.result.get("currency"), str)
        or len(record.result["currency"]) != 3
        or type(record.result.get("external_refund_confirmed")) is not bool
        or not isinstance(record.result.get("payment_method"), str)
        or not isinstance(record.result.get("amount"), str)
        or not isinstance(record.result.get("reference"), str)
        or (
            record.result.get("original_payment_event_id") is not None
            and type(record.result.get("original_payment_event_id")) is not int
        )
    ):
        return None

    from financial.models import OrderRefund
    from products.models import Order
    try:
        refund = OrderRefund.objects.get(
            pk=record.result["refund_id"],
            business_id=tenant.business_id,
            order_id=payload["order_id"],
            idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL, challenge.idempotency_key),
        )
        order = Order.objects.get(pk=payload["order_id"], business_id=tenant.business_id)
    except (OrderRefund.DoesNotExist, Order.DoesNotExist):
        return None

    if (
        order.status != Order.Status.CANCELLED
        or order.payment_status != Order.PaymentStatus.REFUNDED
        or refund.payment_method != record.result["payment_method"]
        or str(refund.amount) != record.result["amount"]
        or refund.amount_minor != record.result["amount_minor"]
        or refund.currency != record.result["currency"]
        or refund.reference != record.result["reference"]
        or refund.external_refund_confirmed != record.result["external_refund_confirmed"]
        or refund.original_payment_event_id != record.result["original_payment_event_id"]
        or refund.reason != payload["reason"].strip()
    ):
        return None
    return dict(record.result)


def _completed_execution_result(*, challenge, actor, tenant):
    """Read the already-committed result; never creates or replays execution."""
    if challenge.capability_id == "orders.refund":
        return _completed_order_refund_result(challenge=challenge, actor=actor, tenant=tenant)
    if challenge.capability_id == "orders.update":
        return _completed_order_update_result(challenge=challenge, actor=actor, tenant=tenant)
    if challenge.capability_id == "orders.record_actual_consumption":
        return _completed_actual_consumption_result(challenge=challenge, actor=actor, tenant=tenant)
    if challenge.capability_id == "orders.create_for_business":
        from capabilities.confirmation import _canonical_execution_payload

        payload = challenge.execution_payload
        if (
            challenge.capability_version != "1.0.0"
            or challenge.status != ConfirmationChallenge.Status.CONSUMED
            or challenge.actor_id != actor.actor_id
            or challenge.business_id != tenant.business_id
            or challenge.table_session_id is not None
            or challenge.approved_by_actor_id != actor.actor_id
            or challenge.approved_at is None or challenge.consumed_at is None
            or not isinstance(payload, dict)
            or not isinstance(payload.get("idempotency_key"), str)
            or not isinstance(challenge.idempotency_key, str)
            or payload["idempotency_key"] != challenge.idempotency_key
        ):
            return None
        try:
            canonical = _canonical_execution_payload(
                capability_id=challenge.capability_id,
                version=challenge.capability_version,
                payload=payload,
            )
        except (CapabilityError, TypeError, ValueError, KeyError):
            return None
        if canonical != payload:
            return None
        expected = hashlib.sha256(challenge.idempotency_key.encode("utf-8")).hexdigest()
        if challenge.idempotency_digest != expected or challenge.input_digest != payload_digest(payload):
            return None
        scope = f"{challenge.capability_id}@{challenge.capability_version}:{actor.actor_id}:{tenant.business_id}:no-session"
        try:
            record = IdempotencyRecord.objects.get(scope=scope, key=challenge.idempotency_key)
        except IdempotencyRecord.DoesNotExist:
            return None
        if (
            record.completed_at is None or record.fingerprint != challenge.input_digest
            or not isinstance(record.result, dict)
            or set(record.result) != {"id", "status"}
            or type(record.result.get("id")) is not int
            or record.result.get("status") != "pending"
        ):
            return None
        from products.models import Order
        if not Order.objects.filter(
            pk=record.result["id"], business_id=tenant.business_id,
            idempotency_key=challenge.idempotency_key, status="pending",
        ).exists():
            return None
        return {"id": record.result["id"], "status": "pending"}
    if challenge.capability_id.startswith("menus."):
        return _completed_menu_mutation_result(challenge=challenge, actor=actor, tenant=tenant)
    if challenge.capability_id == "employees.update_role":
        return _completed_employee_role_update_result(challenge=challenge, actor=actor, tenant=tenant)
    if challenge.capability_id == "employees.deactivate":
        return _completed_employee_deactivation_result(challenge=challenge, actor=actor, tenant=tenant)
    if challenge.capability_id == "businesses.update_profile":
        return _completed_business_profile_result(
            challenge=challenge,
            actor=actor,
            tenant=tenant,
        )
    if (
        challenge.capability_id not in {"orders.update_status", "orders.cancel"}
        or challenge.capability_version != "1.0.0"
        or challenge.status != ConfirmationChallenge.Status.CONSUMED
        or challenge.actor_id != actor.actor_id
        or challenge.business_id != tenant.business_id
        or challenge.table_session_id is not None
        or challenge.approved_by_actor_id != actor.actor_id
        or challenge.approved_at is None
        or challenge.consumed_at is None
        or not isinstance(challenge.execution_payload, dict)
        or (
            set(challenge.execution_payload) != {"order_id", "status"}
            if challenge.capability_id == "orders.update_status"
            else set(challenge.execution_payload) != {"order_id"}
        )
        or type(challenge.execution_payload.get("order_id")) is not int
        or challenge.execution_payload["order_id"] < 1
        or (
            challenge.execution_payload.get("status") not in _COMPLETED_ORDER_STATUSES
            if challenge.capability_id == "orders.update_status"
            else False
        )
        or not isinstance(challenge.idempotency_key, str)
        or not challenge.idempotency_key
    ):
        return None

    expected_key_digest = hashlib.sha256(
        challenge.idempotency_key.encode("utf-8")
    ).hexdigest()
    if challenge.idempotency_digest != expected_key_digest:
        return None
    if challenge.input_digest != payload_digest(challenge.execution_payload):
        return None

    scope = (
        f"{challenge.capability_id}@{challenge.capability_version}:"
        f"{actor.actor_id}:{tenant.business_id}:no-session"
    )
    try:
        record = IdempotencyRecord.objects.get(scope=scope, key=challenge.idempotency_key)
    except IdempotencyRecord.DoesNotExist:
        return None
    if (
        record.completed_at is None
        or record.fingerprint != challenge.input_digest
        or not isinstance(record.result, dict)
        or set(record.result) != {"id", "status"}
        or type(record.result.get("id")) is not int
        or record.result["id"] < 1
        or not isinstance(record.result.get("status"), str)
        or record.result["status"] not in _COMPLETED_ORDER_STATUSES
        or (
            challenge.capability_id == "orders.cancel"
            and record.result["status"] != "cancelled"
        )
    ):
        return None
    return {"id": record.result["id"], "status": record.result["status"]}


class ConfirmationChallengeAPIView(APIView):
    """Authenticated EatHub confirmation surface; the locator is never authority."""

    permission_classes = [IsAuthenticated]

    def get(self, request, locator: str):
        challenge = _load_challenge(locator)
        actor, tenant = _trusted_context(request=request, challenge=challenge)
        if challenge.expires_at <= timezone.now() and challenge.status != ConfirmationChallenge.Status.CONSUMED:
            return _no_store(Response(
                {"code": "CONFIRMATION_EXPIRED", "detail": "This confirmation request has expired."},
                status=410,
            ))
        if challenge.status == ConfirmationChallenge.Status.CONSUMED:
            response = Response({
                "status": "completed",
                "capability": challenge.capability_id,
                "version": challenge.capability_version,
                "operation": challenge.operation_summary,
                "result": _completed_execution_result(
                    challenge=challenge,
                    actor=actor,
                    tenant=tenant,
                ),
            })
        elif challenge.status in (ConfirmationChallenge.Status.PENDING, ConfirmationChallenge.Status.APPROVED):
            response = Response({
                "status": challenge.status,
                "capability": challenge.capability_id,
                "version": challenge.capability_version,
                "operation": challenge.operation_summary,
                "expires_at": challenge.expires_at,
            })
        else:
            return _no_store(Response(
                {"code": "CONFIRMATION_UNAVAILABLE", "detail": "This confirmation request is no longer available."},
                status=409,
            ))
        response["Cache-Control"] = "no-store"
        response["Referrer-Policy"] = "no-referrer"
        return _no_store(response)

    def post(self, request, locator: str):
        challenge = _load_challenge(locator)
        actor, tenant = _trusted_context(request=request, challenge=challenge)
        try:
            approved = ConfirmationEvidenceService().approve(
                locator=locator,
                authenticated_actor=actor,
                tenant=tenant,
            )
            result = _execute_approved_challenge(
                locator=locator, challenge=approved, actor=actor, tenant=tenant,
            )
        except CapabilityError as exc:
            response = Response({"code": exc.code, "detail": exc.message}, status=_error_status(exc))
            return _no_store(response)

        response = Response({
            "status": "completed",
            "capability": approved.capability_id,
            "version": approved.capability_version,
            "result": dict(result.data),
        })
        return _no_store(response)


class ConfirmationCompletedResultAPIView(APIView):
    """Read only the committed result bound to this consumed challenge."""

    permission_classes = [IsAuthenticated]

    def get(self, request, locator: str):
        challenge = _load_challenge(locator)
        actor, tenant = _trusted_context(request=request, challenge=challenge)
        result = _completed_execution_result(
            challenge=challenge,
            actor=actor,
            tenant=tenant,
        )
        if result is None:
            return _no_store(Response(
                {"code": "CONFIRMATION_RESULT_UNAVAILABLE", "detail": "No completed result is available for this confirmation."},
                status=409,
            ))
        return _no_store(Response({
            "status": "completed",
            "capability": challenge.capability_id,
            "version": challenge.capability_version,
            "result": result,
        }))
