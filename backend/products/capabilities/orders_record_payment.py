"""Confirmed, tenant-scoped in-person cash/card payment receipts."""
from __future__ import annotations

from uuid import UUID, uuid5

from rest_framework.exceptions import ValidationError

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    IdempotencyMode, Risk, TenantMode,
)
from products import bootstrap
from products.models import Order, OrderPaymentEvent
from products.services.order_service import OrderService


_IDEMPOTENCY_NAMESPACE = UUID("a7aef68b-9a8d-4c55-9a4c-c7a74b6a8e11")

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["order_id", "method", "amount_minor"],
    "properties": {
        "order_id": {"type": "integer", "minimum": 1},
        "method": {"type": "string", "enum": ["cash", "card"]},
        "amount_minor": {"type": "integer", "minimum": 1},
        "reference": {"type": "string", "maxLength": 128},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["receipt_id", "order_id", "payment_status", "method", "amount_minor", "currency", "source"],
    "properties": {
        "receipt_id": {"type": "integer", "minimum": 1},
        "order_id": {"type": "integer", "minimum": 1},
        "payment_status": {"type": "string", "const": "paid"},
        "method": {"type": "string", "enum": ["cash", "card"]},
        "amount_minor": {"type": "integer", "minimum": 1},
        "currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
        "source": {"type": "string", "const": "STAFF"},
        "reference": {"type": "string"},
        "created_at": {"type": "string"},
    },
}


def _trusted_context(context):
    business_id = context.tenant.business_id
    actor_id = context.actor.actor_id
    if (
        not isinstance(business_id, str) or not business_id.isascii()
        or not business_id.isdecimal() or int(business_id) < 1
        or not isinstance(actor_id, str) or not actor_id.isascii()
        or not actor_id.isdecimal() or int(actor_id) < 1
    ):
        raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified restaurant membership is required.")
    if not {"orders.update", "payments.manage"}.issubset(context.actor.permissions):
        raise CapabilityError("PERMISSION_DENIED", "The current member cannot record restaurant payment receipts.")
    raw_key = context.idempotency_key
    key = uuid5(_IDEMPOTENCY_NAMESPACE, raw_key) if isinstance(raw_key, str) and raw_key else None
    return int(business_id), int(actor_id), key


def _validate(payload, context):
    business_id, actor_id, key = _trusted_context(context)
    if key is None:
        raise CapabilityError("IDEMPOTENCY_KEY_REQUIRED", "A verified confirmation idempotency key is required.")
    if (
        not isinstance(payload, dict)
        or set(payload) - {"order_id", "method", "amount_minor", "reference"}
        or type(payload.get("order_id")) is not int or payload["order_id"] < 1
        or payload.get("method") not in ("cash", "card")
        or type(payload.get("amount_minor")) is not int or payload["amount_minor"] < 1
        or ("reference" in payload and (
            not isinstance(payload["reference"], str) or len(payload["reference"]) > 128
        ))
    ):
        raise CapabilityError("PAYMENT_RECEIPT_INPUT_INVALID", "Provide a valid order, cash/card method and positive amount in minor units.")

    order = Order.objects.filter(pk=payload["order_id"], business_id=business_id).first()
    if order is None:
        raise CapabilityError("ORDER_NOT_FOUND", "The order is unavailable in this restaurant.")
    existing = OrderPaymentEvent.objects.filter(
        business_id=business_id,
        idempotency_key=key,
        event_type=OrderPaymentEvent.EventType.PAYMENT_SETTLED,
    ).first()
    if existing is not None:
        fingerprint = OrderService._in_person_payment_fingerprint(
            business_id=business_id,
            order_id=payload["order_id"],
            method=payload["method"],
            amount_minor=payload["amount_minor"],
            reference=payload.get("reference", ""),
        )
        if existing.payload_fingerprint != fingerprint:
            raise CapabilityError("IDEMPOTENCY_CONFLICT", "This confirmation key was already used for a different payment receipt.")
        return business_id, actor_id, key

    if order.currency is None:
        raise CapabilityError("ORDER_CURRENCY_UNKNOWN", "This historical order has no currency snapshot and cannot be settled.")
    if order.status in (Order.Status.CANCELLED, Order.Status.FAILED):
        raise CapabilityError("ORDER_NOT_SETTLEABLE", "Cancelled or failed orders cannot be settled.")
    if order.payment_status == Order.PaymentStatus.PAID:
        raise CapabilityError("ORDER_ALREADY_SETTLED", "This order is already settled.")
    if order.payment_status == Order.PaymentStatus.FAILED:
        raise CapabilityError(
            "PAYMENT_RECONCILIATION_REQUIRED",
            "Failed payments require explicit reconciliation before a new receipt can be recorded.",
        )
    try:
        expected_minor = OrderService._amount_minor_units(order.total_amount, order.currency)
    except ValidationError as exc:
        raise CapabilityError("ORDER_AMOUNT_INVALID", "The order total cannot be represented in the currency's minor unit.") from exc
    if payload["amount_minor"] != expected_minor:
        raise CapabilityError("PAYMENT_AMOUNT_MISMATCH", "The receipt amount must exactly match the outstanding order total.")
    return business_id, actor_id, key


def build_restaurant_member_record_payment_capability(*, record_payment=None):
    record = record_payment or bootstrap.record_order_in_person_payment

    def validate(payload, context):
        return _validate(payload, context)

    def handler(payload, context):
        business_id, actor_id, key = _validate(payload, context)
        try:
            order, event = record(
                business_id=business_id,
                order_id=payload["order_id"],
                actor_id=actor_id,
                idempotency_key=key,
                method=payload["method"],
                amount_minor=payload["amount_minor"],
                reference=payload.get("reference", ""),
            )
        except ValidationError as exc:
            raise CapabilityError("PAYMENT_RECEIPT_REJECTED", "The payment receipt could not be recorded for the current order state or amount.") from exc
        return {
            "receipt_id": event.pk,
            "order_id": order.pk,
            "payment_status": order.payment_status,
            "method": order.payment_method,
            "amount_minor": event.amount_minor,
            "currency": event.currency,
            "source": event.source,
            "reference": event.reference,
            "created_at": event.created_at.isoformat(),
        }

    return CapabilityDefinition(
        capability_id="orders.record_payment",
        version="1.0.0",
        summary="Record a full in-person cash or card payment",
        description=(
            "Record a full cash/card payment already received by the restaurant. "
            "The order currency and exact amount are resolved and verified by EatHub. "
            "This does not call a gateway or move funds. Explicit confirmation is required."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=handler,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE,
        risk=Risk.HIGH,
        required_scopes=frozenset({"orders.update", "payments.manage"}),
        confirmation=ConfirmationMode.EXPLICIT_USER,
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="confidential",
        allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
        rate_limit_class="restaurant_order_mutation",
        availability=Availability.CONFIRMATION_ONLY,
        preflight_handler=validate,
    )


def build_restaurant_member_record_payment_registry(*, record_payment=None):
    registry = CapabilityRegistry()
    registry.register(build_restaurant_member_record_payment_capability(record_payment=record_payment))
    return registry
