"""Durable, EatHub-owned confirmation challenge lifecycle.

The opaque locator is only a lookup handle, never an authorization credential.
Callers must derive actor identity from an authenticated EatHub session before
calling approve(); MCP transport input, elicitation responses and URL visits
must never be treated as approval evidence.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from decimal import Decimal, InvalidOperation
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from capabilities.models import ConfirmationChallenge
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    OperationEvidence,
    TenantContext,
    payload_digest,
)


DEFAULT_CONFIRMATION_TTL = timedelta(minutes=5)

_SUPPORTED_EXECUTION_CAPABILITIES = {("orders.create_for_business", "1.0.0"), ("orders.update", "1.0.0"), ("orders.update_status", "1.0.0"), ("orders.cancel", "1.0.0"), ("orders.refund", "1.0.0"), ("orders.record_actual_consumption", "1.0.0"), ("businesses.update_profile", "1.0.0"), ("employees.update_role", "1.0.0"), ("employees.deactivate", "1.0.0"), ("menus.create", "1.0.0"), ("menus.update", "1.0.0"), ("menus.delete", "1.0.0"), ("menus.create_item", "1.0.0"), ("menus.update_item", "1.0.0"), ("menus.delete_item", "1.0.0")}
_ORDER_STATUSES = frozenset({
    "confirmed", "preparing", "ready", "completed", "cancelled", "failed",
})
_BUSINESS_PROFILE_FIELDS = {"name": 255, "number": 20, "address": 2000}


_MENU_FIELDS = {
    "name": ("string", 120),
    "category": ("string", 120),
    "description": ("nullable_string", 2000),
    "sort_order": ("integer", None),
    "is_active": ("boolean", None),
}
_MENU_ITEM_FIELDS = {
    "product_id": ("nullable_positive_integer", None),
    "recipe_id": ("nullable_positive_integer", None),
    "name": ("string", 120),
    "description": ("nullable_string", 2000),
    "price": ("money", None),
    "image_url": ("nullable_string", 500),
    "is_available": ("boolean", None),
}
_MENU_ITEM_UPDATE_FIELDS = {
    key: value for key, value in _MENU_ITEM_FIELDS.items()
    if key not in {"name", "price"}
}
_MENU_ITEM_UPDATE_FIELDS.update({"name": ("string", 120), "price": ("money", None)})


def _is_valid_menu_price(value) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return False
    return (
        amount.is_finite()
        and Decimal("0") <= amount <= Decimal("99999999.99")
        and amount.as_tuple().exponent >= -2
    )


def _validate_menu_fields(values: dict, fields: dict) -> dict:
    if not isinstance(values, dict) or not set(values).issubset(fields):
        raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
    canonical = {}
    for field, value in values.items():
        kind, limit = fields[field]
        valid = (
            (kind == "string" and isinstance(value, str) and 1 <= len(value) <= limit)
            or (kind == "nullable_string" and (value is None or (isinstance(value, str) and len(value) <= limit)))
            or (kind == "integer" and type(value) is int)
            or (kind == "nullable_integer" and (value is None or type(value) is int))
            or (kind == "positive_integer" and type(value) is int and value > 0)
            or (kind == "nullable_positive_integer" and (value is None or (type(value) is int and value > 0)))
            or (kind == "boolean" and type(value) is bool)
            or (kind == "nullable_boolean" and (value is None or type(value) is bool))
            or (kind == "money" and _is_valid_menu_price(value))
        )
        if not valid:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        canonical[field] = value
    return canonical


def _canonical_menu_payload(capability_id: str, payload: dict) -> dict:
    if capability_id == "menus.create":
        if not isinstance(payload, dict) or not {"name", "category", "items"}.issubset(payload) or not set(payload).issubset(set(_MENU_FIELDS) | {"items"}):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        result = _validate_menu_fields({k: v for k, v in payload.items() if k != "items"}, _MENU_FIELDS)
        if not isinstance(payload["items"], list) or not 1 <= len(payload["items"]) <= 100:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        result["items"] = []
        for item in payload["items"]:
            clean = _validate_menu_fields(item, _MENU_ITEM_FIELDS)
            if not {"name", "price"}.issubset(clean):
                raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
            result["items"].append(clean)
        return result
    if capability_id == "menus.update":
        if not isinstance(payload, dict) or type(payload.get("menu_id")) is not int or payload["menu_id"] < 1:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        allowed = set(_MENU_FIELDS) | {"menu_id", "items"}
        if not set(payload).issubset(allowed):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        result = {"menu_id": payload["menu_id"]}
        result.update(_validate_menu_fields({k: v for k, v in payload.items() if k not in {"menu_id", "items"}}, _MENU_FIELDS))
        if len(result) == 1 and "items" not in payload:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        if "items" in payload:
            if not isinstance(payload["items"], list) or len(payload["items"]) > 100:
                raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
            result["items"] = []
            for item in payload["items"]:
                if not isinstance(item, dict) or not set(item).issubset(set(_MENU_ITEM_UPDATE_FIELDS) | {"id"}):
                    raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
                if "id" in item:
                    if type(item["id"]) is not int or item["id"] < 1:
                        raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
                    clean = {"id": item["id"]}
                    clean.update(_validate_menu_fields({k: v for k, v in item.items() if k != "id"}, _MENU_ITEM_UPDATE_FIELDS))
                else:
                    clean = _validate_menu_fields(item, _MENU_ITEM_FIELDS)
                    if not {"name", "price"}.issubset(clean):
                        raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
                result["items"].append(clean)
        return result
    if capability_id == "menus.delete":
        if set(payload) != {"menu_id"} or type(payload.get("menu_id")) is not int or payload["menu_id"] < 1:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"menu_id": payload["menu_id"]}
    if capability_id == "menus.create_item":
        if not isinstance(payload, dict) or not {"menu_id", "name", "price"}.issubset(payload) or type(payload.get("menu_id")) is not int or payload["menu_id"] < 1:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        result = {"menu_id": payload["menu_id"]}
        result.update(_validate_menu_fields({k: v for k, v in payload.items() if k != "menu_id"}, _MENU_ITEM_FIELDS))
        return result
    if capability_id == "menus.update_item":
        if not isinstance(payload, dict) or type(payload.get("item_id")) is not int or payload["item_id"] < 1 or not set(payload).issubset(set(_MENU_ITEM_UPDATE_FIELDS) | {"item_id"}):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        result = {"item_id": payload["item_id"]}
        result.update(_validate_menu_fields({k: v for k, v in payload.items() if k != "item_id"}, _MENU_ITEM_UPDATE_FIELDS))
        if len(result) == 1:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return result
    if capability_id == "menus.delete_item":
        if set(payload) != {"item_id"} or type(payload.get("item_id")) is not int or payload["item_id"] < 1:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"item_id": payload["item_id"]}
    raise CapabilityError("CONFIRMATION_EXECUTION_UNSUPPORTED", "This capability cannot be resumed through confirmation yet.")


def _canonical_execution_payload(*, capability_id: str, version: str, payload: dict) -> dict:
    if (capability_id, version) not in _SUPPORTED_EXECUTION_CAPABILITIES:
        raise CapabilityError("CONFIRMATION_EXECUTION_UNSUPPORTED", "This capability cannot be resumed through confirmation yet.")
    if not isinstance(payload, dict):
        raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
    if capability_id.startswith("menus."):
        return _canonical_menu_payload(capability_id, payload)
    if capability_id == "orders.create_for_business":
        required = {"idempotency_key", "order_type", "items"}
        allowed = required | {"customer_id", "table", "notes"}
        if not required.issubset(payload) or not set(payload).issubset(allowed):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        try:
            key = str(__import__("uuid").UUID(payload["idempotency_key"]))
        except (ValueError, TypeError, AttributeError):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        if payload["order_type"] not in {"dine_in", "takeaway", "delivery"}:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        customer_id, table, notes = payload.get("customer_id"), payload.get("table"), payload.get("notes")
        if customer_id is not None and (type(customer_id) is not int or customer_id < 1):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        if table is not None and (type(table) is not int or table < 1):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        if notes is not None and (not isinstance(notes, str) or len(notes) > 2000):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        items = payload["items"]
        if not isinstance(items, list) or not 1 <= len(items) <= 100:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        canonical_items = []
        for item in items:
            if not isinstance(item, dict) or not {"menu_item_id", "quantity"}.issubset(item) or not set(item).issubset({"menu_item_id", "quantity", "notes"}):
                raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
            menu_item_id, quantity, item_notes = item.get("menu_item_id"), item.get("quantity"), item.get("notes")
            if type(menu_item_id) is not int or menu_item_id < 1 or type(quantity) is not int or not 1 <= quantity <= 1000:
                raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
            if item_notes is not None and (not isinstance(item_notes, str) or len(item_notes) > 1000):
                raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
            clean = {"menu_item_id": menu_item_id, "quantity": quantity}
            if "notes" in item:
                clean["notes"] = item_notes
            canonical_items.append(clean)
        result = {"idempotency_key": key, "order_type": payload["order_type"], "items": canonical_items}
        if "customer_id" in payload: result["customer_id"] = customer_id
        if "table" in payload: result["table"] = table
        if "notes" in payload: result["notes"] = notes
        return result
    if capability_id == "orders.update":
        allowed = {"order_id", "table", "order_type", "notes"}
        if (
            type(payload.get("order_id")) is not int
            or payload["order_id"] < 1
            or not (set(payload) - {"order_id"})
            or not set(payload).issubset(allowed)
        ):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        result = {"order_id": payload["order_id"]}
        if "table" in payload:
            table = payload["table"]
            if table is not None and (type(table) is not int or table < 1):
                raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
            result["table"] = table
        if "order_type" in payload:
            if not isinstance(payload["order_type"], str) or payload["order_type"] not in {"dine_in", "takeaway", "delivery"}:
                raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
            result["order_type"] = payload["order_type"]
        if "notes" in payload:
            notes = payload["notes"]
            if notes is not None and (not isinstance(notes, str) or len(notes) > 2000):
                raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
            result["notes"] = notes
        return result
    if capability_id == "orders.cancel":
        if set(payload) != {"order_id"} or type(payload.get("order_id")) is not int or payload["order_id"] < 1:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"order_id": payload["order_id"]}
    if capability_id == "orders.refund":
        required = {"order_id", "reason"}
        allowed = required | {"reference", "confirm_external_refund"}
        if (
            not required.issubset(payload)
            or not set(payload).issubset(allowed)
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
        ):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        result = {"order_id": payload["order_id"], "reason": payload["reason"]}
        if "reference" in payload:
            result["reference"] = payload["reference"]
        if "confirm_external_refund" in payload:
            result["confirm_external_refund"] = payload["confirm_external_refund"]
        return result
    if capability_id == "orders.refund":
        return _order_refund_confirmation_context(
            payload=payload, business_id=business_id
        )[0]
    if capability_id == "orders.update_status":
        if set(payload) != {"order_id", "status"}:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        order_id, status = payload.get("order_id"), payload.get("status")
        if type(order_id) is not int or order_id < 1 or not isinstance(status, str) or status not in _ORDER_STATUSES:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"order_id": order_id, "status": status}
    if capability_id == "orders.record_actual_consumption":
        required = {"order_id", "lines"}
        if (
            not required.issubset(payload)
            or not set(payload).issubset(required)
            or type(payload.get("order_id")) is not int
            or payload["order_id"] < 1
            or not isinstance(payload.get("lines"), list)
            or not 1 <= len(payload["lines"]) <= 100
        ):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        lines, seen = [], set()
        for line in payload["lines"]:
            if (
                not isinstance(line, dict)
                or not {"requirement_id", "quantity"}.issubset(line)
                or not set(line).issubset({"requirement_id", "quantity", "unit"})
                or type(line.get("requirement_id")) is not int
                or line["requirement_id"] < 1
                or line["requirement_id"] in seen
                or not isinstance(line.get("quantity"), str)
                or not re.fullmatch(r"(?:0|[1-9][0-9]{0,23})(?:\.[0-9]{1,12})?", line["quantity"])
                or ("unit" in line and line["unit"] not in {"kg", "g", "l", "ml", "pc", "pk"})
            ):
                raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
            seen.add(line["requirement_id"])
            clean = {"requirement_id": line["requirement_id"], "quantity": line["quantity"]}
            if "unit" in line:
                clean["unit"] = line["unit"]
            lines.append(clean)
        return {"order_id": payload["order_id"], "lines": lines}
    if capability_id == "employees.update_role":
        if set(payload) != {"membership_id", "role_id"}:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        if any(type(payload.get(field)) is not int or payload[field] < 1 for field in ("membership_id", "role_id")):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"membership_id": payload["membership_id"], "role_id": payload["role_id"]}
    if capability_id == "employees.deactivate":
        if set(payload) != {"membership_id"} or type(payload.get("membership_id")) is not int or payload["membership_id"] < 1:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"membership_id": payload["membership_id"]}
    if not payload or not set(payload).issubset(_BUSINESS_PROFILE_FIELDS):
        raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
    canonical = {}
    for field, value in payload.items():
        if type(value) is not str or len(value) > _BUSINESS_PROFILE_FIELDS[field] or (field == "name" and not value.strip()):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        canonical[field] = value
    return canonical


def _menu_item_operation_summary(item: dict) -> dict:
    summary = {key: value for key, value in item.items() if key != "image_url"}
    if "image_url" in item:
        summary["image_url_changed"] = True
    return summary


def _order_refund_confirmation_context(*, payload: dict, business_id: str):
    """Bind the exact amount, currency and original receipt shown for approval."""
    from products.models import Order, OrderPaymentEvent
    from products.services.order_service import OrderService

    if not isinstance(business_id, str) or not business_id.isdecimal():
        raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "A verified restaurant is required.")
    order = Order.objects.select_related("business").filter(
        pk=payload["order_id"], business_id=int(business_id)
    ).first()
    if order is None or not order.currency:
        raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "The refundable order is unavailable.")

    original_payment_event_id = None
    if order.payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT:
        amount, _ = OrderService._validated_order_settlement(
            order=order, business=order.business
        )
        amount_minor = OrderService._amount_minor_units(amount, order.currency)
    else:
        receipts = list(OrderPaymentEvent.objects.filter(
            business_id=int(business_id),
            order_id_snapshot=order.pk,
            event_type=OrderPaymentEvent.EventType.PAYMENT_SETTLED,
            to_payment_status=Order.PaymentStatus.PAID,
            to_payment_method=order.payment_method,
            source="STAFF",
            currency=order.currency,
            amount_minor__gt=0,
        ).order_by("pk")[:2])
        if len(receipts) != 1:
            raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "The original payment receipt is unavailable.")
        receipt = receipts[0]
        if receipt.to_total_amount is None or OrderService._amount_minor_units(
            receipt.to_total_amount, receipt.currency
        ) != receipt.amount_minor:
            raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "The original payment receipt requires reconciliation.")
        amount_minor = receipt.amount_minor
        amount = Decimal(amount_minor).scaleb(
            -OrderService._currency_minor_unit_exponent(receipt.currency)
        )
        original_payment_event_id = receipt.pk

    if order.payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT:
        amount = Decimal(amount_minor).scaleb(
            -OrderService._currency_minor_unit_exponent(order.currency)
        )
    snapshot = {
        "expected_refund_amount_minor": amount_minor,
        "expected_refund_currency": order.currency,
        "expected_original_payment_event_id": original_payment_event_id,
    }
    summary = {
        "title": "Refund and cancel restaurant order",
        "order_id": order.pk,
        "target_order_status": "cancelled",
        "payment_method": order.payment_method,
        "amount": str(amount),
        "amount_minor": amount_minor,
        "currency": order.currency,
        "reason": payload["reason"].strip(),
        "refund_reference": payload.get("reference", "").strip(),
        "external_refund_confirmed": payload.get("confirm_external_refund", False),
    }
    return summary, snapshot


def _operation_summary(capability_id: str, payload: dict, *, business_id: str | None = None) -> dict:
    if capability_id == "menus.create":
        return {
            "title": "Create menu",
            "name": payload["name"],
            "menu_changes": {key: value for key, value in payload.items() if key not in {"name", "items"}},
            "items": [_menu_item_operation_summary(item) for item in payload["items"]],
        }
    if capability_id == "menus.update":
        summary = {"title": "Update menu", "menu_id": payload["menu_id"]}
        changes = {key: value for key, value in payload.items() if key not in {"menu_id", "items"}}
        if changes:
            summary["menu_changes"] = changes
        if "items" in payload:
            summary["items"] = [
                _menu_item_operation_summary(item) for item in payload["items"]
            ]
        return summary
    if capability_id == "menus.delete":
        return {"title": "Delete menu", "menu_id": payload["menu_id"]}
    if capability_id == "menus.create_item":
        return {
            "title": "Add menu item",
            "menu_id": payload["menu_id"],
            "item": _menu_item_operation_summary({k: v for k, v in payload.items() if k != "menu_id"}),
        }
    if capability_id == "menus.update_item":
        return {
            "title": "Update menu item",
            "item_id": payload["item_id"],
            "changes": _menu_item_operation_summary({k: v for k, v in payload.items() if k != "item_id"}),
        }
    if capability_id == "menus.delete_item":
        return {"title": "Delete menu item", "item_id": payload["item_id"]}
    if capability_id == "orders.create_for_business":
        return {
            "title": "Create restaurant order",
            "order_type": payload["order_type"],
            "customer_id": payload.get("customer_id"),
            "table": payload.get("table"),
            "items": [{"menu_item_id": item["menu_item_id"], "quantity": item["quantity"]} for item in payload["items"]],
            "item_count": len(payload["items"]),
        }
    if capability_id == "orders.update":
        return {
            "title": "Update restaurant order",
            "order_id": payload["order_id"],
            "changes": {key: value for key, value in payload.items() if key != "order_id"},
        }
    if capability_id == "orders.cancel":
        return {
            "title": "Cancel restaurant order",
            "order_id": payload["order_id"],
            "target_status": "cancelled",
        }
    if capability_id == "orders.update_status":
        return {"title": "Update order status", "order_id": payload["order_id"], "target_status": payload["status"]}
    if capability_id == "orders.record_actual_consumption":
        return {
            "title": "Record actual order consumption",
            "order_id": payload["order_id"],
            "lines": [
                {
                    "requirement_id": line["requirement_id"],
                    "quantity": line["quantity"],
                    **({"unit": line["unit"]} if "unit" in line else {}),
                }
                for line in payload["lines"]
            ],
        }
    if capability_id == "employees.update_role":
        return {"title": "Change employee role", "membership_id": payload["membership_id"], "target_role_id": payload["role_id"]}
    return {"title": "Update business profile", "changes": dict(payload)}



def _employee_deactivation_confirmation_context(*, payload: dict, actor: ActorContext, tenant: TenantContext):
    """Resolve the employee and bind the exact active-role snapshot before approval."""
    from accounts.enums import RoleCode
    from accounts.models import Business, Membership, Permission, RolePermission

    if (
        not isinstance(actor.actor_id, str) or not actor.actor_id.isascii()
        or not actor.actor_id.isdecimal() or int(actor.actor_id) < 1
        or not isinstance(tenant.business_id, str) or not tenant.business_id.isascii()
        or not tenant.business_id.isdecimal() or int(tenant.business_id) < 1
        or "employees.deactivate" not in actor.permissions
    ):
        raise CapabilityError("PERMISSION_DENIED", "An authorized active business Owner is required.")

    business_id, actor_id = int(tenant.business_id), int(actor.actor_id)
    if not Business.objects.filter(pk=business_id, is_active=True).exists():
        raise CapabilityError("EMPLOYEE_MEMBERSHIP_UNAVAILABLE", "The selected employee is unavailable.")
    owner_membership = Membership.objects.select_related("role").filter(
        business_id=business_id, user_id=actor_id, is_active=True, user__is_active=True,
    ).first()
    if (
        owner_membership is None
        or owner_membership.role.code != RoleCode.OWNER
        or owner_membership.role.is_system is not True
        or owner_membership.role.business_id != business_id
    ):
        raise CapabilityError("PERMISSION_DENIED", "An active system Owner is required.")
    permission = Permission.objects.filter(code="employees.deactivate").first()
    if permission is None or not RolePermission.objects.filter(
        role_id=owner_membership.role_id, permission_id=permission.pk,
    ).exists():
        raise CapabilityError("PERMISSION_DENIED", "The Owner no longer has employee deactivation permission.")

    target = Membership.objects.select_related("user", "role").filter(
        pk=payload["membership_id"], business_id=business_id, is_active=True,
        user__is_active=True, business__is_active=True,
    ).first()
    if target is None or target.role.business_id != business_id:
        raise CapabilityError("EMPLOYEE_MEMBERSHIP_UNAVAILABLE", "The selected employee is unavailable.")
    if target.user_id == actor_id:
        raise CapabilityError("PERMISSION_DENIED", "An Owner cannot deactivate their own membership.")
    if target.role.code == RoleCode.OWNER and target.role.is_system:
        active_owners = Membership.objects.filter(
            business_id=business_id, is_active=True, user__is_active=True,
            role__business_id=business_id, role__code=RoleCode.OWNER, role__is_system=True,
        ).count()
        if active_owners <= 1:
            raise CapabilityError("EMPLOYEE_DEACTIVATION_CONFLICT", "The last active business Owner cannot be deactivated.")

    summary = {
        "title": "Deactivate employee membership",
        "employee_name": target.user.name,
        "membership_id": target.pk,
        "current_role_name": target.role.name,
    }
    snapshot = {
        "expected_membership_active": True,
        "expected_current_role_id": target.role_id,
    }
    return summary, snapshot


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _locator_digest(locator: str) -> str:
    if not isinstance(locator, str) or len(locator) < 32 or len(locator) > 256:
        raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.")
    return _digest(locator)


def _validate_summary(summary: dict) -> None:
    if not isinstance(summary, dict) or not summary:
        raise CapabilityError("CONFIRMATION_SUMMARY_INVALID", "A server-generated operation summary is required.")
    try:
        encoded = json.dumps(summary, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise CapabilityError("CONFIRMATION_SUMMARY_INVALID", "The operation summary is invalid.") from exc
    if len(encoded.encode("utf-8")) > 8192:
        raise CapabilityError("CONFIRMATION_SUMMARY_INVALID", "The operation summary is too large.")


class ConfirmationEvidenceService:
    """Issue, approve and consume exact-operation challenges in PostgreSQL."""

    def __init__(self, *, ttl=DEFAULT_CONFIRMATION_TTL):
        if not isinstance(ttl, timedelta) or ttl <= timedelta(0) or ttl > timedelta(minutes=15):
            raise ValueError("Confirmation challenge TTL must be positive and no longer than 15 minutes.")
        self._ttl = ttl

    def issue(
        self,
        *,
        capability_id: str,
        version: str,
        input_digest: str,
        actor: ActorContext,
        tenant: TenantContext,
        idempotency_key: str | None = None,
        operation_summary: dict | None = None,
        execution_payload: dict | None = None,
    ) -> tuple[str, ConfirmationChallenge]:
        if not actor.actor_id or len(input_digest) != 64 or not capability_id or not version:
            raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "The operation binding is invalid.")

        canonical_payload = None
        execution_context = None
        if execution_payload is not None:
            if actor.actor_type != ActorType.RESTAURANT_MEMBER or not tenant.business_id or tenant.table_session_id is not None:
                raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "A verified restaurant member and business are required.")
            canonical_payload = _canonical_execution_payload(
                capability_id=capability_id, version=version, payload=execution_payload,
            )
            if payload_digest(canonical_payload) != input_digest:
                raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "The operation binding is invalid.")
            if capability_id == "employees.deactivate":
                operation_summary, execution_context = _employee_deactivation_confirmation_context(
                    payload=canonical_payload, actor=actor, tenant=tenant,
                )
            elif capability_id == "orders.refund":
                operation_summary, execution_context = _order_refund_confirmation_context(
                    payload=canonical_payload, business_id=tenant.business_id,
                )
            else:
                operation_summary = _operation_summary(capability_id, canonical_payload, business_id=tenant.business_id)
            _validate_summary(operation_summary)
            idempotency_key = None
        else:
            if not isinstance(idempotency_key, str) or not idempotency_key:
                raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "A verified actor and idempotency key are required.")
            _validate_summary(operation_summary)

        locator = secrets.token_urlsafe(32)
        with transaction.atomic():
            challenge = ConfirmationChallenge.objects.create(
                locator_digest=_digest(locator),
                capability_id=capability_id,
                capability_version=version,
                input_digest=input_digest,
                actor_id=actor.actor_id,
                business_id=tenant.business_id,
                table_session_id=tenant.table_session_id,
                idempotency_digest=_digest(idempotency_key) if idempotency_key else "0" * 64,
                idempotency_key=idempotency_key or "",
                execution_payload=canonical_payload,
                execution_context=execution_context,
                operation_summary=operation_summary,
                expires_at=timezone.now() + self._ttl,
            )
            if canonical_payload is not None:
                # Server-owned challenge-specific key: internal deduplication only.
                challenge.idempotency_key = f"confirmation:{challenge.pk}:{secrets.token_urlsafe(24)}"
                challenge.idempotency_digest = _digest(challenge.idempotency_key)
                challenge.save(update_fields=("idempotency_key", "idempotency_digest"))
        return locator, challenge

    def approve(
        self,
        *,
        locator: str,
        authenticated_actor: ActorContext,
        tenant: TenantContext,
    ) -> ConfirmationChallenge:
        """Approve only when caller supplies identity from an authenticated EatHub session."""
        if not authenticated_actor.actor_id:
            raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "Sign in to confirm this operation.")
        expired = False
        with transaction.atomic():
            try:
                challenge = ConfirmationChallenge.objects.select_for_update().get(
                    locator_digest=_locator_digest(locator)
                )
            except ConfirmationChallenge.DoesNotExist as exc:
                raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.") from exc

            now = timezone.now()
            if (
                challenge.actor_id != authenticated_actor.actor_id
                or challenge.business_id != tenant.business_id
                or challenge.table_session_id != tenant.table_session_id
            ):
                raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "This confirmation belongs to another account or context.")

            # A browser may lose the POST response after the approval transaction
            # commits. Permit the same authenticated actor to observe that durable
            # result again; this does not create new evidence or extend its TTL.
            if challenge.status == ConfirmationChallenge.Status.CONSUMED:
                if (
                    challenge.approved_by_actor_id != authenticated_actor.actor_id
                    or challenge.approved_at is None
                    or challenge.consumed_at is None
                ):
                    raise CapabilityError("CONFIRMATION_CHALLENGE_UNAVAILABLE", "The confirmation request is no longer available.")
                return challenge

            if challenge.status == ConfirmationChallenge.Status.APPROVED:
                if (
                    challenge.approved_by_actor_id != authenticated_actor.actor_id
                    or challenge.approved_at is None
                ):
                    raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "This confirmation belongs to another account or context.")
                if challenge.expires_at <= now:
                    challenge.status = ConfirmationChallenge.Status.EXPIRED
                    challenge.save(update_fields=("status",))
                    expired = True
                else:
                    return challenge
            elif challenge.status != ConfirmationChallenge.Status.PENDING:
                raise CapabilityError("CONFIRMATION_CHALLENGE_UNAVAILABLE", "The confirmation request is no longer available.")
            elif challenge.expires_at <= now:
                challenge.status = ConfirmationChallenge.Status.EXPIRED
                challenge.save(update_fields=("status",))
                expired = True

            if not expired:
                challenge.status = ConfirmationChallenge.Status.APPROVED
                challenge.approved_at = now
                challenge.approved_by_actor_id = authenticated_actor.actor_id
                challenge.save(update_fields=("status", "approved_at", "approved_by_actor_id"))

        # Raise only after the atomic block commits, otherwise the EXPIRED
        # transition would be rolled back together with the expected API error.
        if expired:
            raise CapabilityError("CONFIRMATION_EXPIRED", "The confirmation request has expired.")
        return challenge

    def revoke(
        self,
        *,
        locator: str,
        authenticated_actor: ActorContext,
        tenant: TenantContext,
    ) -> ConfirmationChallenge:
        """Allow the same authenticated actor to invalidate an unconsumed challenge."""
        if not authenticated_actor.actor_id:
            raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "Sign in to revoke this operation.")
        expired = False
        with transaction.atomic():
            try:
                challenge = ConfirmationChallenge.objects.select_for_update().get(
                    locator_digest=_locator_digest(locator)
                )
            except ConfirmationChallenge.DoesNotExist as exc:
                raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.") from exc

            if (
                challenge.actor_id != authenticated_actor.actor_id
                or challenge.business_id != tenant.business_id
                or challenge.table_session_id != tenant.table_session_id
            ):
                raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "This confirmation belongs to another account or context.")
            if challenge.expires_at <= timezone.now():
                if challenge.status in (ConfirmationChallenge.Status.PENDING, ConfirmationChallenge.Status.APPROVED):
                    challenge.status = ConfirmationChallenge.Status.EXPIRED
                    challenge.save(update_fields=("status",))
                expired = True
            elif challenge.status not in (
                ConfirmationChallenge.Status.PENDING,
                ConfirmationChallenge.Status.APPROVED,
            ):
                raise CapabilityError("CONFIRMATION_CHALLENGE_UNAVAILABLE", "The confirmation request can no longer be revoked.")
            else:
                challenge.status = ConfirmationChallenge.Status.REVOKED
                challenge.save(update_fields=("status",))
        if expired:
            raise CapabilityError("CONFIRMATION_EXPIRED", "The confirmation request has expired.")
        return challenge

    def lock_challenge_for_execution(self, *, locator: str) -> ConfirmationChallenge:
        """Lock a challenge for the full execution/replay decision transaction."""
        if not transaction.get_connection().in_atomic_block:
            raise RuntimeError("Confirmation execution requires an outer database transaction.")
        try:
            return ConfirmationChallenge.objects.select_for_update().get(
                locator_digest=_locator_digest(locator)
            )
        except ConfirmationChallenge.DoesNotExist as exc:
            raise CapabilityError(
                "CONFIRMATION_CHALLENGE_INVALID",
                "The confirmation challenge is invalid.",
            ) from exc

    def assert_consumed_binding(
        self,
        *,
        challenge: ConfirmationChallenge,
        actor: ActorContext,
        tenant: TenantContext,
        capability_id: str,
        version: str,
        input_digest: str,
        idempotency_key: str,
    ) -> None:
        """Validate a consumed challenge before permitting an idempotent replay."""
        if not transaction.get_connection().in_atomic_block:
            raise RuntimeError("Consumed challenge replay validation requires an outer transaction.")
        if challenge.status != ConfirmationChallenge.Status.CONSUMED:
            raise CapabilityError(
                "CONFIRMATION_REQUIRED",
                "A consumed confirmation is required for replay.",
            )
        if (
            not actor.actor_id
            or challenge.actor_id != actor.actor_id
            or challenge.approved_by_actor_id != actor.actor_id
            or challenge.business_id != tenant.business_id
            or challenge.table_session_id != tenant.table_session_id
            or challenge.capability_id != capability_id
            or challenge.capability_version != version
            or challenge.input_digest != input_digest
            or challenge.idempotency_digest != _digest(idempotency_key)
            or (challenge.idempotency_key and challenge.idempotency_key != idempotency_key)
            or challenge.approved_at is None
            or challenge.consumed_at is None
        ):
            raise CapabilityError(
                "CONFIRMATION_BINDING_MISMATCH",
                "The consumed confirmation does not match this exact operation.",
            )

    def consume_for_execution(
        self,
        *,
        locator: str,
        actor: ActorContext,
        tenant: TenantContext,
        capability_id: str,
        version: str,
        input_digest: str,
        idempotency_key: str,
    ) -> OperationEvidence:
        """Consume once; caller MUST invoke dispatcher in this same outer transaction."""
        if not transaction.get_connection().in_atomic_block:
            raise RuntimeError("Confirmation consumption must run inside the domain execution transaction.")
        try:
            challenge = ConfirmationChallenge.objects.select_for_update().get(
                locator_digest=_locator_digest(locator)
            )
        except ConfirmationChallenge.DoesNotExist as exc:
            raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.") from exc

        now = timezone.now()
        if challenge.expires_at <= now:
            # The caller owns the outer transaction; expiry is enforced by expires_at.
            # Persisting EXPIRED here would be rolled back with the rejected execution.
            raise CapabilityError("CONFIRMATION_EXPIRED", "The confirmation request has expired.")
        if challenge.status != ConfirmationChallenge.Status.APPROVED:
            raise CapabilityError("CONFIRMATION_REQUIRED", "A fresh approved confirmation is required.")
        if (
            challenge.actor_id != actor.actor_id
            or challenge.approved_by_actor_id != actor.actor_id
            or challenge.business_id != tenant.business_id
            or challenge.table_session_id != tenant.table_session_id
            or challenge.capability_id != capability_id
            or challenge.capability_version != version
            or challenge.input_digest != input_digest
            or challenge.idempotency_digest != _digest(idempotency_key)
            or (challenge.idempotency_key and challenge.idempotency_key != idempotency_key)
        ):
            raise CapabilityError("CONFIRMATION_BINDING_MISMATCH", "The confirmation does not match this exact operation.")

        challenge.status = ConfirmationChallenge.Status.CONSUMED
        challenge.consumed_at = now
        challenge.save(update_fields=("status", "consumed_at"))
        expected_membership_active = None
        expected_current_role_id = None
        expected_refund_amount_minor = None
        expected_refund_currency = None
        expected_original_payment_event_id = None
        if capability_id == "employees.deactivate":
            snapshot = challenge.execution_context
            if (
                not isinstance(snapshot, dict)
                or set(snapshot) != {"expected_membership_active", "expected_current_role_id"}
                or snapshot.get("expected_membership_active") is not True
                or type(snapshot.get("expected_current_role_id")) is not int
                or snapshot["expected_current_role_id"] < 1
            ):
                raise CapabilityError("CONFIRMATION_BINDING_MISMATCH", "The employee membership snapshot is invalid.")
            expected_membership_active = snapshot["expected_membership_active"]
            expected_current_role_id = snapshot["expected_current_role_id"]
        elif capability_id == "orders.refund":
            snapshot = challenge.execution_context
            if (
                not isinstance(snapshot, dict)
                or set(snapshot) != {
                    "expected_refund_amount_minor",
                    "expected_refund_currency",
                    "expected_original_payment_event_id",
                }
                or type(snapshot.get("expected_refund_amount_minor")) is not int
                or snapshot["expected_refund_amount_minor"] < 1
                or not isinstance(snapshot.get("expected_refund_currency"), str)
                or not re.fullmatch(r"[A-Z]{3}", snapshot["expected_refund_currency"])
                or (
                    snapshot.get("expected_original_payment_event_id") is not None
                    and (
                        type(snapshot["expected_original_payment_event_id"]) is not int
                        or snapshot["expected_original_payment_event_id"] < 1
                    )
                )
            ):
                raise CapabilityError("CONFIRMATION_BINDING_MISMATCH", "The refund quote snapshot is invalid.")
            expected_refund_amount_minor = snapshot["expected_refund_amount_minor"]
            expected_refund_currency = snapshot["expected_refund_currency"]
            expected_original_payment_event_id = snapshot["expected_original_payment_event_id"]
        return OperationEvidence(
            capability_id=capability_id,
            version=version,
            input_digest=input_digest,
            actor_id=actor.actor_id,
            business_id=tenant.business_id,
            table_session_id=tenant.table_session_id,
            verified_by_actor_id=actor.actor_id,
            expected_membership_active=expected_membership_active,
            expected_current_role_id=expected_current_role_id,
            expected_refund_amount_minor=expected_refund_amount_minor,
            expected_refund_currency=expected_refund_currency,
            expected_original_payment_event_id=expected_original_payment_event_id,
        )
