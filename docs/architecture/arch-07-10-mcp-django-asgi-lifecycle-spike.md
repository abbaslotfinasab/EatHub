# ARCH-07.10 — Django/MCP ASGI Lifecycle Composition Spike

**Status:** Isolated implementation spike; not approved for production mounting  
**Branch:** `arch/07-10-mcp-django-asgi-lifecycle`  
**Depends on:** ARCH-07.09 SDK spike

## Problem

The MCP Python SDK's Streamable HTTP application is a Starlette ASGI application
with a lifespan-managed session manager. A naive Starlette `Mount` beneath
another ASGI application does not guarantee that the mounted child's lifespan
is entered. Starting Django's ASGI callable alone therefore cannot be assumed
to initialize the MCP session manager.

## Spike implementation

`backend/mcp_sdk_spike/asgi_composition.py` introduces
`McpDjangoASGI`, a small ASGI composition harness:

- delegates HTTP requests matching the exact configured MCP prefix to the
  MCP sub-application;
- delegates all other HTTP requests and non-HTTP scopes to the existing
  Django ASGI callable;
- enters the MCP sub-application's Starlette lifespan context when the root
  ASGI server sends `lifespan.startup`;
- exits that context before acknowledging `lifespan.shutdown`;
- emits `lifespan.startup.failed` and refuses startup if the MCP lifespan
  cannot initialize;
- rejects a root MCP path and uses path-boundary matching, so `/mcp/v10`
  does not accidentally match `/mcp/v1`.

The MCP sub-application must be created with the same `streamable_http_path`
as the configured composition prefix. This spike intentionally does not
rewrite the path or modify the Django URL resolver.

## Tests

The isolated MCP workflow discovers `*_spike_case.py` tests and now includes:

1. exact MCP-prefix routing and delegation to Django;
2. prefix-collision rejection;
3. MCP lifespan startup and graceful shutdown;
4. fail-closed behavior when MCP startup raises;
5. invalid root-prefix rejection.

The tests use lightweight ASGI callables and a Starlette-compatible lifespan
contract. They do not claim to certify deployment-server behavior or client
compatibility.

## Explicit non-goals and safety boundary

- No change to `backend/EatHub/asgi.py`.
- No new production dependency in `backend/requirements.txt`.
- No MCP route, URL, endpoint, public listener, deployment, ingress or secret.
- No capability registration and no access to Django models or database.
- No OAuth, Actor/Tenant/TableSession resolver, audit/rate-limit/idempotency
  adapter, or public tool discovery.
- No production readiness claim.

## Decision

Keep the composition harness isolated until a separate implementation review
chooses the process topology (single composed ASGI process versus separately
hosted MCP process), server lifecycle semantics, deployment health checks,
timeouts/concurrency limits, observability and graceful-shutdown behavior.
Production mounting remains blocked by the ARCH-07.09 authentication,
context-resolution and durable-operational-port prerequisites.
