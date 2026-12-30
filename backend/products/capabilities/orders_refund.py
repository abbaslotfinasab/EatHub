"""Confirmed, tenant-scoped full refunds for paid restaurant orders."""
from __future__ import annotations

import logging

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    IdempotencyMode, Risk, TenantMode,
)
from products.bootstrap import create_order_refund
from products.models import Order, OrderPaymentEvent
from products.services.order_service import OrderService


INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["order_id", "reason"],
    "properties": {
        "order_id": {"type": "integer", "minimum": 1},
        "reason": {"type": "string", "minLength": 1, "maxLength": 500},
        "reference": {"type": "string", "maxLength": 128},
        "confirm_external_refund": {"type": "boolean"},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "refund_id", "order_id", "status", "payment_method", "amount",
        "amount_minor", "currency", "external_refund_confirmed",
    ],
    "properties": {
        "refund_id": {"type": "integer", "minimum": 1},
        "order_id": {"type": "integer", "minimum": 1},
        "status": {"type": "string", "const": "refunded"},
        "payment_method": {"type": "string", "enum": ["cash", "card", "customer_account"]},
        "amount": {"type": "string", "minLength": 1},
        "amount_minor": {"type": "integer", "minimum": 1},
        "currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
        "reference": {"type": "string"},
        "external_refund_confirmed": {"type": "boolean"},
        "original_payment_event_id": {"type": ["integer", "null"]},
    },
}

_REQUIRED_PERMISSIONS = frozenset({"payments.manage"})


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
    if not _REQUIRED_PERMISSIONS.issubset(context.actor.permissions):
        raise CapabilityError(
            "PERMISSION_DENIED",
            "The current member cannot manage restaurant payments and refunds.",
        )

    from accounts.enums import RoleCode
    from accounts.models import Membership, Permission, RolePermission

    membership = Membership.objects.select_related("role").filter(
        business_id=int(business_id),
        user_id=int(actor_id),
        is_active=True,
        user__is_active=True,
        business__is_active=True,
    ).first()
    if membership is None or membership.role.code not in {
        RoleCode.OWNER, RoleCode.MANAGER, RoleCode.ACCOUNTANT,
    }:
        raise CapabilityError(
            "PERMISSION_DENIED",
            "Only an active restaurant Owner, Manager or Accountant can issue refunds.",
        )
    payment_permission = Permission.objects.filter(code="payments.manage").first()
    if payment_permission is None or not RolePermission.objects.filter(
        role_id=membership.role_id, permission_id=payment_permission.pk
    ).exists():
        raise CapabilityError(
            "PERMISSION_DENIED",
            "The current restaurant role does not have payment management permission.",
        )
    return int(business_id), int(actor_id)


def _validate_request(payload, context):
    business_id, actor_id = _trusted_context(context)
    if (
        not isinstance(payload, dict)
        or not {"order_id", "reason"}.issubset(payload)
        or not set(payload).issubset({
            "order_id", "reason", "reference", "confirm_external_refund"
        })
        or type(payload.get("order_id")) is not int or payload["order_id"] < 1
        or not isinstance(payload.get("reason"), str)
        or not payload["reason"].strip() or len(payload["reason"]) > 500
        or ("reference" in payload and (
            not isinstance(payload["reference"], str) or len(payload["reference"]) > 128
        ))
        or ("confirm_external_refund" in payload
            and type(payload["confirm_external_refund"]) is not bool)
    ):
        raise CapabilityError("ORDER_REFUND_INPUT_INVALID", "Provide an order, refund reason and valid external receipt details.")

    order = Order.objects.filter(pk=payload["order_id"], business_id=business_id).first()
    if order is None:
        raise CapabilityError("ORDER_NOT_FOUND", "The order is unavailable in this restaurant.")
    if order.payment_status != Order.PaymentStatus.PAID:
        raise CapabilityError("ORDER_NOT_REFUNDABLE", "Only a paid order can be refunded.")
    if not order.currency:
        raise CapabilityError(
            "ORDER_CURRENCY_UNKNOWN",
            "This historical order has no currency snapshot and cannot be refunded until reconciled.",
        )

    reference = payload.get("reference", "").strip()
    confirmed = payload.get("confirm_external_refund", False)
    if order.payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT:
        if confirmed:
            raise CapabilityError(
                "EXTERNAL_REFUND_NOT_APPLICABLE",
                "Customer-account refunds are processed through the verified wallet ledger.",
            )
        try:
            amount, _ = OrderService._validated_order_settlement(
                order=order, business=order.business
            )
            amount_minor = OrderService._amount_minor_units(amount, order.currency)
        except Exception as exc:
            raise CapabilityError("WALLET_REFUND_UNAVAILABLE", "The wallet settlement requires reconciliation.") from exc
        if not order.customer_id or amount <= 0 or amount_minor <= 0:
            raise CapabilityError("WALLET_REFUND_UNAVAILABLE", "No valid wallet settlement exists to refund.")
    elif order.payment_method in (Order.PaymentMethod.CASH, Order.PaymentMethod.CARD):
        if confirmed is not True or not reference:
            raise CapabilityError(
                "EXTERNAL_REFUND_EVIDENCE_REQUIRED",
                "Complete the full cash/card refund outside EatHub, then provide its receipt reference and explicit confirmation.",
            )
        receipts = OrderPaymentEvent.objects.filter(
            business_id=business_id,
            order_id_snapshot=order.pk,
            event_type=OrderPaymentEvent.EventType.PAYMENT_SETTLED,
            to_payment_status=Order.PaymentStatus.PAID,
            to_payment_method=order.payment_method,
            source="STAFF",
            currency=order.currency,
            amount_minor__gt=0,
        )
        if receipts.count() != 1:
            raise CapabilityError(
                "ORIGINAL_PAYMENT_RECEIPT_REQUIRED",
                "A cash/card refund requires exactly one immutable original payment receipt.",
            )
        receipt = receipts.first()
        if receipt.to_total_amount is None or (
            OrderService._amount_minor_units(
                receipt.to_total_amount, receipt.currency
            ) != receipt.amount_minor
        ):
            raise CapabilityError(
                "PAYMENT_RECEIPT_RECONCILIATION_REQUIRED",
                "The original payment receipt is inconsistent and requires reconciliation.",
            )
        if receipt.to_total_amount is None or (
            OrderService._amount_minor_units(
                receipt.to_total_amount, receipt.currency
            ) != receipt.amount_minor
        ):
            raise CapabilityError(
                "PAYMENT_RECEIPT_RECONCILIATION_REQUIRED",
                "The original payment receipt is inconsistent and requires reconciliation.",
            )
    else:
        raise CapabilityError("ORDER_PAYMENT_METHOD_UNSUPPORTED", "This order payment method cannot be refunded.")

    return business_id, actor_id


def build_restaurant_member_order_refund_capability(*, refund_order=None):
    refund = refund_order or create_order_refund

    def validate(payload, context):
        return _validate_request(payload, context)

    def handler(payload, context):
        business_id, actor_id = _validate_request(payload, context)
        evidence = context.confirmation
        if (
            evidence is None
            or evidence.expected_refund_amount_minor is None
            or evidence.expected_refund_currency is None
        ):
            raise CapabilityError(
                "CONFIRMATION_BINDING_MISMATCH",
                "The approved refund amount and currency snapshot is unavailable.",
            )
        try:
            result = refund(
                business_id=business_id,
                order_id=payload["order_id"],
                actor_id=actor_id,
                validated_data={
                    "idempotency_key": context.idempotency_key,
                    "reason": payload["reason"].strip(),
                    "reference": payload.get("reference", "").strip(),
                    "confirm_external_refund": payload.get("confirm_external_refund", False),
                    "expected_refund_amount_minor": evidence.expected_refund_amount_minor,
                    "expected_refund_currency": evidence.expected_refund_currency,
                    "expected_original_payment_event_id": evidence.expected_original_payment_event_id,
                },
            )
        except Exception as exc:
            logging.getLogger(__name__).exception("Confirmed order refund execution failed")
            from rest_framework.exceptions import ValidationError
            if isinstance(exc, ValidationError):
                if isinstance(exc.detail, dict) and "confirmation" in exc.detail:
                    raise CapabilityError(
                        "REFUND_QUOTE_CHANGED",
                        "The approved refund amount, currency or original receipt changed. Request a new confirmation.",
                    ) from exc
                raise CapabilityError(
                    "ORDER_REFUND_REJECTED",
                    "The refund could not be completed for the current order or payment evidence.",
                ) from exc
            raise
        return {
            "refund_id": result.id,
            "order_id": result.order_id,
            "status": "refunded",
            "payment_method": result.payment_method,
            "amount": str(result.amount),
            "amount_minor": result.amount_minor,
            "currency": result.currency,
            "reference": result.reference,
            "external_refund_confirmed": result.external_refund_confirmed,
            "original_payment_event_id": result.original_payment_event_id,
        }

    return CapabilityDefinition(
        capability_id="orders.refund",
        version="1.0.0",
        summary="Refund a paid restaurant order",
        description=(
            "Issue one full refund for a paid order in the verified restaurant. "
            "Customer-account refunds are credited through the wallet ledger. "
            "Cash/card refunds must already have been completed outside EatHub by "
            "an authorized operator and require the external refund receipt reference "
            "plus explicit attestation. The original payment receipt, order currency, "
            "amount, tenant and actor are verified by EatHub. This does not call a "
            "gateway, process card data, or support partial refunds."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=handler,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE,
        risk=Risk.HIGH,
        required_scopes=_REQUIRED_PERMISSIONS,
        confirmation=ConfirmationMode.EXPLICIT_USER,
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="confidential",
        allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
        rate_limit_class="restaurant_order_mutation",
        availability=Availability.CONFIRMATION_ONLY,
        preflight_handler=validate,
    )


def build_restaurant_member_order_refund_registry(*, refund_order=None):
    registry = CapabilityRegistry()
    registry.register(
        build_restaurant_member_order_refund_capability(refund_order=refund_order)
    )
    return registry
