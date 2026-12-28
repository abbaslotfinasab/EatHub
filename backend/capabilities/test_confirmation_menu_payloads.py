from unittest import TestCase

from capabilities.types import CapabilityError
from capabilities.confirmation import (
    _canonical_execution_payload,
    _operation_summary,
)


class ConfirmedMenuPayloadTests(TestCase):
    def test_all_six_menu_operations_have_strict_canonical_payloads(self):
        cases = {
            "menus.create": {
                "name": "Lunch",
                "category": "Food",
                "items": [{"name": "Soup", "price": 12.5}],
            },
            "menus.update": {"menu_id": 12, "name": "Dinner"},
            "menus.delete": {"menu_id": 12},
            "menus.create_item": {"menu_id": 12, "name": "Soup", "price": 12.5},
            "menus.update_item": {"item_id": 22, "is_available": False},
            "menus.delete_item": {"item_id": 22},
        }
        for capability_id, payload in cases.items():
            with self.subTest(capability=capability_id):
                self.assertEqual(
                    _canonical_execution_payload(
                        capability_id=capability_id, version="1.0.0", payload=payload,
                    ),
                    payload,
                )
                self.assertTrue(_operation_summary(capability_id, payload)["title"])

    def test_unknown_fields_and_tenant_authority_are_rejected(self):
        cases = (
            ("menus.delete", {"menu_id": 12, "business_id": 99}),
            ("menus.create_item", {"menu_id": 12, "name": "Soup", "price": 4, "actor_id": 8}),
            ("menus.update_item", {"item_id": 22, "business_id": 99, "price": 4}),
            ("menus.delete_item", {"item_id": 22, "force": True}),
        )
        for capability_id, payload in cases:
            with self.subTest(capability=capability_id), self.assertRaises(CapabilityError):
                _canonical_execution_payload(
                    capability_id=capability_id, version="1.0.0", payload=payload,
                )

    def test_menu_ids_and_prices_are_validated(self):
        invalid = (
            ("menus.delete", {"menu_id": True}),
            ("menus.delete_item", {"item_id": 0}),
            ("menus.create_item", {"menu_id": 2, "name": "Soup", "price": -1}),
            ("menus.update_item", {"item_id": 2, "price": float("inf")}),
            ("menus.create", {"name": "Lunch", "items": [{"name": "Soup"}]}),
        )
        for capability_id, payload in invalid:
            with self.subTest(capability=capability_id), self.assertRaises(CapabilityError):
                _canonical_execution_payload(
                    capability_id=capability_id, version="1.0.0", payload=payload,
                )

    def test_nested_menu_updates_reject_unbound_item_ids_and_extra_fields(self):
        valid = {
            "menu_id": 12,
            "items": [
                {"id": 30, "price": 14.0},
                {"name": "Salad", "price": 8.0},
            ],
        }
        self.assertEqual(
            _canonical_execution_payload(
                capability_id="menus.update", version="1.0.0", payload=valid,
            ),
            valid,
        )
        invalid = {
            "menu_id": 12,
            "items": [{"id": 30, "business_id": 99}],
        }
        with self.assertRaises(CapabilityError):
            _canonical_execution_payload(
                capability_id="menus.update", version="1.0.0", payload=invalid,
            )

    def test_operation_summaries_are_server_generated_and_minimized(self):
        payload = {"menu_id": 12, "name": "Dinner"}
        summary = _operation_summary("menus.update", payload)
        self.assertEqual(summary, {
            "title": "Update menu",
            "menu_id": 12,
            "menu_changes": {"name": "Dinner"},
        })
        item_summary = _operation_summary(
            "menus.update_item",
            {"item_id": 22, "price": 8.5, "is_available": False},
        )
        self.assertEqual(item_summary["changes"], {"price": 8.5, "is_available": False})
        self.assertNotIn("business_id", summary)

    def test_model_constraints_reject_null_fields_and_invalid_prices(self):
        invalid = (
            ("menus.create", {
                "name": "Lunch",
                "category": "Food",
                "sort_order": None,
                "items": [{"name": "Soup", "price": 5}],
            }),
            ("menus.create", {
                "name": "Lunch",
                "category": None,
                "items": [{"name": "Soup", "price": 5}],
            }),
            ("menus.create_item", {
                "menu_id": 2,
                "name": "Soup",
                "price": 5,
                "image_url": "x" * 501,
            }),
            ("menus.create", {
                "name": "Lunch",
                "category": "Food",
                "is_active": None,
                "items": [{"name": "Soup", "price": 5}],
            }),
            ("menus.create_item", {
                "menu_id": 2,
                "name": "Soup",
                "price": 1.239,
            }),
            ("menus.create_item", {
                "menu_id": 2,
                "name": "Soup",
                "price": 100000000,
            }),
            ("menus.update_item", {
                "item_id": 2,
                "image_url": "x" * 501,
            }),
        )
        for capability_id, payload in invalid:
            with self.subTest(capability=capability_id), self.assertRaises(CapabilityError):
                _canonical_execution_payload(
                    capability_id=capability_id, version="1.0.0", payload=payload,
                )

    def test_only_exact_capability_version_is_supported(self):
        with self.assertRaises(CapabilityError):
            _canonical_execution_payload(
                capability_id="menus.delete", version="2.0.0", payload={"menu_id": 12},
            )
