# EatHub Capability Contract Examples — v1

- Status: Proposed examples for contract review
- Date: 2026-12-06
- Schema primitives: `contracts/v1/capability-contracts.schema.json`
- Canonical definitions: `capability-contract-standard.md` and `capability-catalog-v1.md`

These examples are illustrative contract payloads, not live API requests or proof of implementation. Server-resolved actor, tenant, membership and table context are deliberately absent from caller input.

## 1. Public restaurant discovery

Invocation:

```json
{
  "capability": "restaurant.discover",
  "version": "1.0.0",
  "request_id": "req_01HXYZABCDE12345",
  "correlation_id": "corr_01HXYZABCDE12345",
  "input": {
    "query": "pizza",
    "near": {
      "latitude": 35.7219,
      "longitude": 51.3347,
      "radius_m": 5000
    },
    "page": {
      "limit": 20
    }
  }
}
```

Successful result:

```json
{
  "data": {
    "items": [
      {
        "restaurant_ref": "rest_public_01HXYZABCDE12345",
        "slug": "sample-pizzeria",
        "display_name": "Sample Pizzeria",
        "cuisine": ["pizza"],
        "public_address": "Example Street",
        "accepting_orders": true
      }
    ]
  },
  "meta": {
    "capability": "restaurant.discover",
    "version": "1.0.0",
    "request_id": "req_01HXYZABCDE12345",
    "correlation_id": "corr_01HXYZABCDE12345",
    "page": {
      "has_more": false,
      "next_cursor": null
    }
  }
}
```

The public projection is explicitly allow-listed. Do not expose private business identifiers, internal financial values, staff, customer or inventory-cost data.

## 2. Menu search

Invocation:

```json
{
  "capability": "menu.search_items",
  "version": "1.0.0",
  "request_id": "req_01HXYZABCDE12346",
  "correlation_id": "corr_01HXYZABCDE12346",
  "input": {
    "restaurant": {
      "slug": "sample-pizzeria"
    },
    "query": "margherita",
    "available_only": true,
    "page": {
      "limit": 20
    }
  }
}
```

Successful result:

```json
{
  "data": {
    "items": [
      {
        "item_ref": "menu_item_01HXYZABCDE12345",
        "name": "Margherita",
        "description": "Tomato, mozzarella and basil",
        "price": {
          "amount_minor": 1250,
          "currency": "EUR"
        },
        "availability": "available",
        "modifier_groups": []
      }
    ]
  },
  "meta": {
    "capability": "menu.search_items",
    "version": "1.0.0",
    "request_id": "req_01HXYZABCDE12346",
    "correlation_id": "corr_01HXYZABCDE12346",
    "page": {
      "has_more": false,
      "next_cursor": null
    }
  }
}
```

Prices are integer minor units with an ISO currency. Availability is informational until the server creates a quote.

## 3. QR table resolution (trusted adapter bootstrap; not model-callable)

The QR resolver runs before the message is dispatched to an LLM. A model must never receive the physical QR token, a TableSession bearer credential or a handoff code.

Resolver-boundary request:

```json
{
  "capability": "table.resolve_context",
  "version": "1.0.0",
  "request_id": "req_01HXYZABCDE12347",
  "correlation_id": "corr_01HXYZABCDE12347",
  "input": {
    "qr_token": "opaque-high-entropy-token-value-from-qr"
  }
}
```

Resolver-only result (not returned to the LLM):

```json
{
  "data": {
    "table_session_ref": "table_session_01HXYZABCDE12345",
    "restaurant": {
      "slug": "sample-pizzeria",
      "display_name": "Sample Pizzeria"
    },
    "table_label": "Table 12",
    "expires_at": "2026-12-06T22:00:00Z",
    "handoff": {
      "code": "single-use-short-lived-code",
      "expires_at": "2026-12-06T20:05:00Z"
    }
  },
  "meta": {
    "capability": "table.resolve_context",
    "version": "1.0.0",
    "request_id": "req_01HXYZABCDE12347",
    "correlation_id": "corr_01HXYZABCDE12347"
  }
}
```

The trusted adapter consumes/intercepts the one-time code before LLM dispatch and retains the verified session binding server-side. The handoff code is never placed in the model prompt or conversation history. The raw QR token is never returned. A session reference is not customer identity and is not authorization by itself; every subsequent operation revalidates the persisted session.

## 4. Create quote

Invocation:

```json
{
  "capability": "checkout.create_quote",
  "version": "1.0.0",
  "request_id": "req_01HXYZABCDE12348",
  "correlation_id": "corr_01HXYZABCDE12348",
  "idempotency_key": "idem_01HXYZABCDE123456789",
  "input": {
    "draft_ref": "cart_draft_01HXYZABCDE12345"
  }
}
```

Successful result:

```json
{
  "data": {
    "quote_ref": "quote_01HXYZABCDE12345",
    "quote_version": 1,
    "quote_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "currency": "EUR",
    "lines": [
      {
        "item_ref": "menu_item_01HXYZABCDE12345",
        "name": "Margherita",
        "quantity": 1,
        "unit_price": {
          "amount_minor": 1250,
          "currency": "EUR"
        },
        "line_total": {
          "amount_minor": 1250,
          "currency": "EUR"
        }
      }
    ],
    "total": {
      "amount_minor": 1250,
      "currency": "EUR"
    },
    "expires_at": "2026-12-06T21:45:00Z",
    "payment_instruction": "Pay the restaurant in person. EatHub does not collect payment."
  },
  "meta": {
    "capability": "checkout.create_quote",
    "version": "1.0.0",
    "request_id": "req_01HXYZABCDE12348",
    "correlation_id": "corr_01HXYZABCDE12348"
  }
}
```

The quote is immutable and server-calculated. Any change in items, modifiers, quantity, availability or price requires a new quote and renewed consent.

## 5. Confirm checkout

Invocation:

```json
{
  "capability": "checkout.confirm",
  "version": "1.0.0",
  "request_id": "req_01HXYZABCDE12349",
  "correlation_id": "corr_01HXYZABCDE12349",
  "idempotency_key": "idem_01HXYZABCDE123456790",
  "input": {
    "quote_ref": "quote_01HXYZABCDE12345",
    "quote_version": 1,
    "quote_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "consent": {
      "accepted": true,
      "displayed_summary_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    "customer": {
      "first_name": "Sara",
      "last_name": "Example",
      "phone": "+4915112345678"
    }
  }
}
```

Successful result:

```json
{
  "data": {
    "order_ref": "order_01HXYZABCDE12345",
    "order_status": "SUBMITTED",
    "restaurant_acceptance": "AWAITING_CONFIRMATION",
    "payment_status": "UNPAID",
    "amount_due": {
      "amount_minor": 1250,
      "currency": "EUR"
    },
    "payment_instruction": "Pay the restaurant in person."
  },
  "meta": {
    "capability": "checkout.confirm",
    "version": "1.0.0",
    "request_id": "req_01HXYZABCDE12349",
    "correlation_id": "corr_01HXYZABCDE12349"
  }
}
```

The first name, last name and phone are stored as an immutable order-level contact snapshot. A phone number entered here is not proof of phone ownership. The response must not say accepted/confirmed by the restaurant unless that state is persisted by the restaurant workflow.

## 6. Read order status

Invocation:

```json
{
  "capability": "orders.get_status",
  "version": "1.0.0",
  "request_id": "req_01HXYZABCDE12350",
  "correlation_id": "corr_01HXYZABCDE12350",
  "input": {
    "order_ref": "order_01HXYZABCDE12345"
  }
}
```

Successful result:

```json
{
  "data": {
    "order_ref": "order_01HXYZABCDE12345",
    "order_status": "PREPARING",
    "payment_status": "UNPAID",
    "amount_due": {
      "amount_minor": 1250,
      "currency": "EUR"
    },
    "customer_message": "The restaurant is preparing your order. Please pay the restaurant directly."
  },
  "meta": {
    "capability": "orders.get_status",
    "version": "1.0.0",
    "request_id": "req_01HXYZABCDE12350",
    "correlation_id": "corr_01HXYZABCDE12350"
  }
}
```

The output is a customer-safe projection. Access requires an authorized customer/session binding or a separate restaurant operator capability; possession of `order_ref` alone is insufficient.

## 7. Normalized error example

```json
{
  "error": {
    "code": "QUOTE_EXPIRED",
    "message": "This quote has expired. Create a new quote before confirming.",
    "retryable": false,
    "details": [
      {
        "field": "quote_ref",
        "code": "EXPIRED",
        "message": "A new quote and explicit confirmation are required."
      }
    ],
    "correlation_id": "corr_01HXYZABCDE12349"
  }
}
```

## 8. Adapter mapping

| Adapter | Inbound mapping | Outbound mapping | Must not do |
|---|---|---|---|
| REST | HTTP auth + request body → canonical invocation | canonical result/error → HTTP status/body | Own pricing, permissions or order transitions |
| MCP | authenticated tool call → canonical invocation | canonical result/error → MCP tool result/error | Read ORM or add provider-specific business rules |
| Telegram | verified webhook + mapped external subject → canonical invocation | canonical result/error → message formatting | Treat chat ID/phone as verified EatHub identity |
| WhatsApp | verified webhook + mapped external subject → canonical invocation | canonical result/error → WhatsApp message template | Treat provider delivery status as order/payment state |
| ChatGPT / Claude / Gemini | supported MCP/client request → canonical invocation | canonical result/error → provider tool result | Assume all provider surfaces support identical auth/features |
| Private CLI | authenticated operator command → canonical invocation | canonical result/error → terminal output | Bypass actor, tenant, scope or audit checks |

Adapters may format text, buttons, cards or protocol wrappers. They must preserve canonical capability ID/version, validation, authorization, idempotency and error semantics.

## 9. Contract test vectors

For each capability and adapter, cover at least:
- valid minimal input;
- missing required field;
- unknown field;
- malformed identifier/version;
- wrong actor type;
- missing/invalid tenant or TableSession context;
- cross-tenant resource reference;
- expired quote/session;
- duplicate idempotency key with same fingerprint;
- same key with different fingerprint;
- provider retry after timeout;
- output schema violation;
- redaction of secrets and PII from errors/logs.

Write capabilities additionally require concurrency tests proving one committed side effect and audit atomicity.
