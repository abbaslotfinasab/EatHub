"""Pure JSON Schema contracts for restaurant order-status updates.

Kept free of Django/application imports so MCP protocol clients and schema
contract tests can validate the handoff without initializing Django.
"""
INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["order_id", "status"],
    "properties": {
        "order_id": {"type": "integer", "minimum": 1},
        "status": {
            "type": "string",
            "enum": [
                "confirmed", "preparing", "ready", "completed",
                "cancelled", "failed",
            ],
        },
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "oneOf": [
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["id", "status"],
            "properties": {
                "id": {"type": "integer", "minimum": 1},
                "status": {
                    "type": "string",
                    "enum": [
                        "pending", "confirmed", "preparing", "ready",
                        "completed", "cancelled", "failed",
                    ],
                },
            },
        },
        {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "status", "capability", "version", "operation",
                "confirmation_url", "expires_at",
            ],
            "properties": {
                "status": {"const": "confirmation_required"},
                "capability": {"const": "orders.update_status"},
                "version": {"const": "1.0.0"},
                "operation": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["title", "order_id", "target_status"],
                    "properties": {
                        "title": {"const": "Update order status"},
                        "order_id": {"type": "integer", "minimum": 1},
                        "target_status": {
                            "type": "string",
                            "enum": [
                                "confirmed", "preparing", "ready",
                                "completed", "cancelled", "failed",
                            ],
                        },
                    },
                },
                "confirmation_url": {"type": "string", "format": "uri", "minLength": 1},
                "expires_at": {"type": "string", "format": "date-time"},
            },
        },
    ],
}
