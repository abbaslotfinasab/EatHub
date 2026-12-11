# ARCH-07.10 — TableContext lifecycle locking matrix

**Status:** Design contract only; implementation and PostgreSQL race tests are still required  
**Related:** ARCH-07.07 TableContext runtime, ARCH-07.09 guest MCP TableSession binding

## 1. Why this document exists

The current TableContext code has multiple independently callable lifecycle use cases. Some lock only a Table, some lock a Handoff or Session row, and several perform bulk updates without first locking the parent resources. The MCP guest resolver performs an unlocked point-in-time read. Those paths do not yet establish a common serialization boundary for a sensitive guest dispatch.

This document records the required lock protocol before code changes. It is not evidence that the protocol is implemented.

## 2. Canonical lock order

For operations that mutate or consume a tenant-owned table context, acquire row locks one resource class at a time in this order:

1. Business
2. Table
3. QR credential
4. TableSession
5. HandoffCode

Within a class, acquire multiple rows in ascending primary-key order. Use explicit select_for_update(of=('self',)) on each query so joined rows are not accidentally locked outside the documented order. Do not rely on select_related() to define lock order.

The Business row is the tenant serialization root. Every guest dispatch and every lifecycle mutation affecting guest authorization must lock and re-check the Business row first. If Business is inactive, fail closed. A business deactivation that locks and marks the Business inactive therefore serializes against all dispatches for that tenant; it need not eagerly lock every descendant merely to make authorization fail closed, although cleanup/revocation may follow asynchronously.

After acquiring the required parent locks, re-read and validate each child row by both its ID and parent relationship. A preliminary unlocked locator read may discover the tenant/resource IDs, but it conveys no authority and MUST be repeated under the canonical locks before acting.

## 3. Lifecycle operation matrix

| Operation | Locator read (non-authoritative) | Required locks before mutation/decision | Required revalidation |
|---|---|---|---|
| Issue/rotate QR | caller supplies business_id + table_id | Business → Table → existing QR credentials (PK order) | Business active; Table belongs to Business and active; revoke prior active credentials and create exactly one new active credential |
| Revoke QR | credential ID + business selector | Business → owning Table → target QR credential | Exact tenant/table ownership; credential belongs to locked Table; current state still revocable |
| QR scan / create session + handoff | HMAC digest resolves candidate credential and parent IDs | Business → Table → QR credential | Digest still matches; Business/Table/QR active; then create Session and Handoff atomically |
| Consume handoff / issue session bearer | handoff digest resolves candidate chain | Business → Table → QR credential → TableSession → HandoffCode | Handoff unconsumed/unexpired; session unrevoked/unexpired and not previously issued; all parents active; consume and issue bearer digest atomically |
| Revoke TableSession | session ID + tenant selector resolves parent IDs | Business → Table → QR credential → TableSession | Full parent chain matches; session still active; revoke only that session |
| Deactivate Table | business_id + table_id | Business → Table → active QR credentials → active Sessions (PK order) | Table belongs to Business; mark inactive and revoke all active descendants atomically |
| Deactivate Business | business ID | Business | Re-check active state; mark inactive while holding tenant root lock. Descendant cleanup may be asynchronous because every dispatch and lifecycle operation must fail on inactive Business under this lock |
| Sensitive guest dispatch | signed token claim contains session ID; initial lookup discovers parent IDs only | Business → Table → QR credential → TableSession | Revalidate active Business/Table/QR/Session, token-session binding, OAuth/policy/scope and capability-specific ownership while locks remain held through the bounded synchronous critical handler |

### Required race outcome

For each operation above, PostgreSQL concurrency tests must establish:

- If revoke/deactivate acquires the common ancestor lock first and commits, a later dispatch must fail before invoking the sensitive handler.
- If dispatch acquires the locks first, it may finish its bounded synchronous database work; the mutation waits and commits only after dispatch releases locks.
- No handler invocation may occur after a revocation/deactivation has committed.
- Concurrent QR rotations leave exactly one active credential.
- QR scan racing QR revoke/rotation either creates a session against a credential that was active at its serialized point or fails; it must never create a session after a revocation that won the lock order.
- Handoff consumption remains single-use under concurrency and must not issue a bearer for a session whose parent chain became inactive first.

## 4. Async boundary and transaction ownership

The MCP SDK callback is async; the Django ORM and current context/dispatcher stack are synchronous. Production ASGI code must call one synchronous function through a single asgiref.sync.sync_to_async(..., thread_sensitive=True) boundary. That synchronous function owns the entire critical unit:

1. validate the provider-issued access token and project a trusted principal;
2. resolve locator IDs without treating them as authority;
3. open transaction.atomic();
4. lock and revalidate Business → Table → QR → Session;
5. build server-authoritative ExecutionContext;
6. enforce capability allow-list, OAuth scope, tenant/RBAC/guest policy, consent and confirmation;
7. invoke bounded synchronous application work;
8. commit/release locks and return a serializable result.

Do not open a transaction in one worker and continue it in another. Do not call synchronous Django ORM from the event loop. Keep the ASGI callback free to await network/transport operations outside the transaction.

## 5. Dispatcher and side-effect boundary

CapabilityDispatcher.invoke() performs schema validation and policy checks, then calls RateLimiter, AuditSink, IdempotencyStore (for writes/deduplicated operations), and the capability handler. The current repository search did not identify production implementations of these ports or a production capability registration/composition root; the MCP adapter's test path uses a synthetic definition/handler.

| Component | Current evidence | Gate |
|---|---|---|
| RateLimiter | Protocol and fail-closed dispatcher hook exist; production adapter not identified | Implement durable bounded adapter; document whether DB-local or external |
| AuditSink | Protocol and fail-closed dispatcher hook exist; production adapter not identified | Define durable audit semantics and ensure audit failure behavior is transactionally correct |
| IdempotencyStore | Protocol and write-path hook exist; production adapter not identified | Implement concurrency-safe durable store and define transaction boundary |
| Capability handlers | No production registered capability composition found in the MCP spike branch; spike test uses synthetic handler | For each real handler, classify DB-only vs external I/O and latency bounds |
| External effects | No production MCP capability path established | Use transactional outbox/job or a separately designed two-phase authorization boundary; never hold row locks across unbounded network calls |

An outbox is not a blanket fix: the authorization decision, idempotency key, outbox row and business state transition must be committed atomically. The worker must re-check the relevant state or consume a durable authorization grant with explicit expiry/revocation semantics before performing an external effect.

## 6. Implementation and test checklist

- [ ] Add a Business repository/locking port and use explicit row-level lock methods.
- [ ] Refactor all TableContext lifecycle use cases and adapters to the canonical order.
- [ ] Locate and refactor every Business deactivation path to lock the Business row before changing active state.
- [x] Refactor QR digest bootstrap so locator resolution is followed by locked Business → Table → QR revalidation before session + handoff creation (focused functional coverage added; PostgreSQL race proof remains open).
- [x] Refactor handoff consume to lock/revalidate Business → Table → QR → Session → Handoff (exact-head CI and lifecycle-race coverage pending).
- [ ] Add a transactional guest-dispatch guard using one thread-sensitive synchronous worker unit.
- [ ] Identify and implement production RateLimiter, AuditSink and IdempotencyStore adapters.
- [ ] Register at least one real guest-safe capability only after its handler is proven bounded and tenant/session-safe.
- [ ] Add PostgreSQL TransactionTestCase races for QR issue/rotation, QR revoke, QR scan/session creation, handoff consumption, session revoke, table deactivate and business deactivate versus sensitive dispatch (handoff-vs-QR-revoke and handoff-vs-session-revoke tests added; exact-head CI pending).
- [ ] Add actual pinned-SDK ASGI invocation tests and Django async-safety checks.
- [ ] Verify exact-head CI and security review. Keep production route unmounted until separate release approval.

## 7. Explicit non-claims

Until every checklist item is implemented and tested:
- the lock order is a design contract, not an implemented guarantee;
- point-in-time session lookup is not dispatch-time revocation protection;
- the MCP SDK spike is not a production MCP integration;
- green CI does not establish production readiness;
- no production OAuth provider, guest grant issuer, durable port adapters, or public MCP route is implied.
## 8. QR bootstrap lock slice — implementation status

`ResolveQrToken` now treats the HMAC digest lookup as a locator only. Within one unit of work it acquires the Business → Table locks through `DjangoTableRepository.lock_for_tenant`, then locks/revalidates the exact QR credential row with `select_for_update(of=("self",))` and confirms the same digest, tenant, table, and active parent state. Session and one-time handoff creation occur before the transaction releases those locks.

Focused application tests cover successful session/handoff creation and fail-closed behavior when the QR is no longer active at locked revalidation. This is not yet a PostgreSQL concurrency/race proof. QR bootstrap vs QR revoke/rotation race tests remain a release gate; do not mark the complete lifecycle matrix done.

## 9. Source inspection findings on the current branch

The following are concrete gaps observed in the current implementation; this section is a code-review record, not a claim that fixes have landed:

- IssueQrCredential locks the Table through DjangoTableRepository.lock_for_tenant, then bulk-revokes QR credentials. The adapter uses select_for_update() together with select_related('business') without an explicit lock target, so PostgreSQL may lock joined Business and Table rows as part of one query; this does not provide the documented explicit Business-first ordering.
- DeactivateTable locks the Table, then bulk-updates QR credentials and Sessions. It does not explicitly acquire Business first or lock descendant rows in the documented order.
- RevokeQrCredential and RevokeTableSession use bulk UPDATE operations without acquiring Business/Table/QR parent locks first.
- ResolveQrToken performs an unlocked digest lookup, then creates Session and Handoff rows. Its later create methods re-check active flags in SQL, but the parent rows are not locked, so a concurrent revoke/deactivation is not serialized by the shared protocol.
- ConsumeHandoffCode locks only the matching Handoff row (select_for_update(of=('self',))) before issuing the session bearer. It does not lock/revalidate Business → Table → QR → Session first.
- DjangoActiveTableSessionReader is an unlocked SELECT; it is a point-in-time check and cannot prevent revocation after resolution but before handler execution.
- BusinessAdmin is a plain ModelAdmin with no custom save_model/delete behavior or tenant-root lock. The Business model has no deactivation service in the inspected accounts model. Admin changes to is_active therefore bypass any TableContext-specific lifecycle protocol unless a common Business save/deactivation boundary is introduced.
- CapabilityDispatcher synchronously invokes RateLimiter, AuditSink and IdempotencyStore as well as the handler. No production adapters or production registration/composition root were identified in the MCP spike; the adapter test case registers a synthetic menu.search_items definition and uses a fake dispatcher.
- McpCapabilityAdapter.call_tool is async but directly calls the synchronous context factory and dispatcher. The ASGI composition module is explicitly a test harness and does not introduce a thread-sensitive worker boundary.

### Implementation implication

Do not patch only the TableContext repositories. First introduce a shared Business lifecycle lock service/port and route Business deactivation (including admin changes) through it; then refactor all TableContext use cases and the dispatch guard to the same explicit lock protocol. Consider disabling direct admin edits to Business.is_active until that service exists. Add a real production composition root and classify handlers/adapters before allowing any handler to execute while locks are held.
- Follow-up guard committed after this review: `BusinessAdmin.readonly_fields = ("is_active",)` prevents admin users from changing Business activation until a shared lifecycle service exists. A focused admin regression test asserts the flag remains read-only. This is only an admin-surface guard; it does not serialize direct ORM updates or implement business deactivation.

## 9. Partial implementation slice (not a completed lock protocol)

Commit `63184b88290f89a9e52756f164efe71b906a660d` changes `DjangoTableRepository.lock_for_tenant` to acquire an active Business row lock first using `select_for_update(of=('self',))`, then lock the active tenant-owned Table row with the same explicit lock target. This removes the previous implicit joined-row lock expansion for the two use cases that already call this repository method: QR issue/rotation and Table deactivation.

Commit `899ef0eaa29a718442e99660cfb1480daa52eb92` adds a regression test proving QR issuance fails closed when the Business is inactive.

**Scope limitation:** this is only the Business → Table prefix for IssueQrCredential and DeactivateTable. RevokeQrCredential, RevokeTableSession, QR scan/session creation, handoff consumption, Business deactivation, and guest dispatch still do not implement the full canonical chain. No TOCTOU guarantee or production readiness claim follows from this slice. PostgreSQL CI for the exact head is pending.

## 10. QR revocation implementation slice

Commit series based on `79f11b46169d5bf00e741997e483725f08f1e54a` adds a first serialized revocation path:

- `RevokeQrCredential` performs a tenant-scoped locator read, then locks/revalidates the active Business → Table parent chain through `DjangoTableRepository.lock_for_tenant`, and finally revokes the QR credential.
- `DjangoQrCredentialRepository.revoke` now locks only the target credential row with `select_for_update(of=("self",))`, rechecks tenant ownership and active parent state, then updates the row.
- The domain port exposes the tenant-scoped QR locator; runtime composition injects the Table repository.
- Application regression coverage includes tenant mismatch and inactive-Business fail-closed behavior.

**Scope limitation:** this is only the QR-revocation path. It does not serialize QR bootstrap/session creation, handoff consumption, session revocation, table deactivation descendants, Business deactivation, or guest dispatch. It is not a completed lifecycle protocol and creates no dispatch-time TOCTOU guarantee. Exact-head CI must pass before this slice is considered validated.


## 11. TableSession revocation implementation slice

A narrow session-revocation path is now implemented in the application and infrastructure layers:

- A tenant-scoped, non-authoritative session locator obtains the session's table and QR credential IDs.
- The use case acquires the active Business → Table chain through `DjangoTableRepository.lock_for_tenant`.
- A dedicated QR adapter locks only the exact QR row with `select_for_update(of=("self",))` and revalidates tenant, table, QR, and parent activity.
- A dedicated session adapter then locks only the exact TableSession row, revalidates its QR binding and active parent chain, and revokes only that session.
- The Django runtime builder now composes this ordered path. Focused regression tests cover success, cross-tenant access, inactive Business, inactive Table, and revoked QR.

**Scope limitation:** this closes only the session-revocation mutation path. QR bootstrap/session creation, handoff consumption, Business deactivation, table-deactivation descendant locking, and guest-dispatch TOCTOU remain unresolved. The new tests and exact-head CI must pass before this slice is considered validated; this does not establish a complete lifecycle protocol or production readiness.

## 12. Handoff exchange locking slice

`ConsumeHandoffCode` now treats the handoff digest lookup and session lookup as locator-only reads, then acquires and revalidates the canonical chain in order: Business → Table → QR credential → TableSession → HandoffCode. The QR credential digest is taken from the credential record, not confused with the session bearer digest. The Handoff row is consumed only after all parent rows are locked and revalidated; the session bearer digest is issued in the same unit of work.

PostgreSQL `TransactionTestCase` race coverage now pauses after the initial handoff locator read, lets QR revocation or TableSession revocation commit, and then resumes the exchange. Both cases assert that no bearer digest is issued and the handoff remains unconsumed. This models the mutation winning the common parent-lock order; it is not a proof for every lifecycle writer or for guest dispatch.

**Scope limitation:** table deactivation descendant locking, Business deactivation, all direct ORM/admin mutation paths, and dispatch-time TOCTOU remain open. The new race tests must pass on the exact PR head before this slice is considered validated. No production MCP route or deployment is authorized.


## 13. Dispatch-boundary source inspection — implementation decision

A fresh source inspection of this branch confirms that a dispatch guard must **not** be added as a broad `transaction.atomic()` wrapper around the current `CapabilityDispatcher.invoke()` yet.

Observed execution order in `backend/capabilities/dispatcher.py`:

1. Resolve capability, validate payload and apply policy.
2. Call `RateLimiter.check()`.
3. Call `IdempotencyStore.execute_once()` for writes/deduplicated operations; that callback executes the capability handler.
4. Call `AuditSink.record()`.

The three operational dependencies are currently Protocols only. No production implementations or real MCP capability registration/composition root were found in this branch. The end-to-end MCP guest test registers a synthetic `menu.search_items` handler and injects a fake Dispatcher. Therefore there is currently no production handler whose transaction/side-effect behavior can be safely classified.

### Required dispatch split before locking

- **Before the lock transaction:** perform network-bound OAuth/JWKS validation and any provider calls. Never hold database row locks while awaiting network I/O.
- **Inside one synchronous, thread-sensitive worker transaction:** resolve locator IDs; acquire Business → Table → QR credential → TableSession locks; revalidate the signed session binding and active parent chain; construct trusted ExecutionContext; perform local authorization and invoke only a bounded, database-local application operation. The transaction must own the complete lock lifetime.
- **Rate limiting:** decide whether the production limiter is DB-local or external. External Redis/network calls must happen outside the row-lock window; the final design must prevent moving an authorization decision across the trusted-context boundary.
- **Idempotency:** the production store must be concurrency-safe and transactionally coordinated with the handler's state transition. A DB-local implementation may participate in the same transaction; a remote store must not wrap a DB transaction callback while holding TableContext locks.
- **Audit:** define durable audit semantics explicitly. A DB-local audit row can be written in the same transaction; an external sink should receive a transactional outbox event after commit. Do not silently swallow audit failure or perform an unbounded network write under row locks.
- **External handler effects:** do not hold Business/Table/QR/Session locks across payment, messaging, LLM, POS, or other remote calls. Persist an authorized command/outbox record atomically with the relevant state transition, then have a worker re-check the session/authorization grant according to an explicit expiry and revocation contract before performing the remote effect.

### Decision / next implementation gate

Do not add a superficial guard around the existing Dispatcher. First implement and test the production operational adapters and register one real guest-safe capability. Classify that handler as database-only or external-effecting, then split Dispatcher into preflight, bounded transactional execution, and post-commit delivery/audit as appropriate. Only then add the guest dispatch guard and PostgreSQL revoke/deactivate-vs-dispatch race tests.

This is a deliberate security stop, not a completed feature. The current unlocked `DjangoActiveTableSessionReader` remains point-in-time only; dispatch-time revocation protection is still **not implemented**. PR #386 remains Draft/Open, and the production MCP route remains unmounted.


## 14. First durable Capability operational adapters

The capabilities Django app now has an initial persistence slice:

- `AuditEvent` stores immutable-by-application audit snapshots: capability/version, actor type and optional actor ID, business ID snapshot, channel, request/correlation IDs, outcome, and occurrence time. It deliberately uses identity snapshots rather than cascading foreign keys.
- `DjangoAuditSink` persists the existing `InvocationAuditEvent` contract to PostgreSQL. Model save/delete and queryset update/delete paths reject mutation; database-owner/superuser access is outside this application-level guard and must be restricted operationally.
- `IdempotencyRecord` has a unique (scope, key) constraint and stores the request fingerprint plus JSON result.
- `DjangoIdempotencyStore` serializes competing requests with a transaction and row lock. It rejects key/fingerprint conflicts, replays completed JSON results, and rolls back the record if the operation raises. A committed incomplete row fails closed.
- The operation callback executes inside the idempotency transaction and is therefore restricted to bounded database-local work. It must not perform network, LLM, messaging, POS, payment, or other irreversible external side effects.

### Explicit remaining boundaries

These adapters are not yet wired into a production MCP composition root or a real registered guest capability. The current Dispatcher writes its success audit event after `execute_once` returns, so audit persistence is durable but is **not yet atomic with a write handler's state transition**. That needs a dispatcher contract change (or transactional outbox) before any write capability is considered production-ready. Failure/denial audit is likewise best-effort only insofar as the sink itself is available; sink failures must continue to fail closed.

A Redis RateLimiter adapter now exists but is not wired into production MCP composition and has only mocked-client tests. Idempotency retention/cleanup policy, database-level audit tamper controls, PostgreSQL concurrency CI for this new adapter, production wiring, and the dispatch-time TableSession TOCTOU guard remain open. This slice does not change the Draft/Open status or authorize route mounting, merge, or deployment.


## 15. Redis rate limiter implementation slice

Commit `ad637fc4d075ddeba40790e4c9d054d18e9d0d87` adds an initial Redis-backed token-bucket adapter:

- `RedisRateLimiter` executes a single Lua script so refill, consume and decision are atomic per bucket.
- Bucket identity is derived only from server-resolved actor type/ID, business ID and TableSession ID; the canonical identity is SHA-256 hashed before use in the Redis key.
- Rate-limit policy is selected by the capability's server-defined `rate_limit_class`; clients cannot select or override it through tool arguments.
- Missing policy, missing Redis configuration and Redis errors fail closed with retryable capability errors.
- `build_redis_rate_limiter()` reads explicit Django settings. `CAPABILITY_RATE_LIMIT_REDIS_URL` and non-empty `CAPABILITY_RATE_LIMIT_POLICIES_JSON` must be configured by the operator. No default quotas are invented.
- Unit tests cover atomic-script invocation, per-session bucket separation, missing policy, backend failure, exhaustion and policy validation.

### Validation and remaining gates

Exact-head CI for `ad637fc4d075ddeba40790e4c9d054d18e9d0d87` passed all 7 checks: Backend CI / Django PostgreSQL 16, MCP OAuth Toolkit compatibility, MCP SDK / Python 3.12, Frontend CI, CodeQL Python and JavaScript/TypeScript, and associated check runs.

The adapter is **not wired into a production MCP composition root**. Tests use a mocked Redis client; no live Redis integration/concurrency test is claimed. Redis configuration and per-class policy values remain deployment-owned. External Redis calls must occur outside any future Business/Table/QR/Session row-lock window; the dispatch design must not hold database locks while waiting on Redis. The canonical guest dispatch TOCTOU guard, real guest-safe handler, provider-specific OAuth/JWKS validator, audit/write atomicity and production ASGI wiring remain open. This slice does not make PR #386 production-ready and does not authorize route mounting, merge or deployment.


## 16. Lifecycle-writer audit: Business and Table

A targeted source audit of the current branch confirms the following supported table-context mutation paths:

| Mutation | Current serialization | Finding |
| --- | --- | --- |
| Issue/rotate QR | `DjangoTableRepository.lock_for_tenant` acquires Business then active Table; QR revocation/creation occurs in the same unit of work | Follows Business → Table → QR ordering |
| Revoke QR | Tenant locator, then Business → Table, then exact QR row lock/revalidation | Follows Business → Table → QR ordering |
| Deactivate Table | Business → Table lock, then Table deactivation and QR/session bulk revocation in one unit of work | Parent locks serialize it with QR/session lifecycle writers; bulk child updates are not a dispatch guard |
| Revoke TableSession | Locator, then Business → Table → QR → Session exact row locks | Follows canonical child ordering |
| Resolve active session | Point-in-time read only; no lifecycle locks held for subsequent capability execution | Dispatch TOCTOU remains open |

### Business active-state gap

`Business.is_active` is a mutable Django model field. The Django admin marks it read-only, which prevents the ordinary admin form from toggling it, but this is not a persistence-level invariant: direct model saves, `QuerySet.update()`, scripts, or future application code can still change it without acquiring the Business row lock. The current accounts application repositories inspected for business profile and inventory settings do not constitute a dedicated active-state lifecycle protocol. No claim is made that all possible Business writers are serialized.

**Required before dispatch locking is considered race-safe:** introduce one explicit Business lifecycle use case/repository that changes active state while locking the Business root first and applies the agreed QR/session invalidation policy in the same transaction; route every supported admin/API/job mutation through it; add tests proving competing Business deactivation and guest dispatch serialize. Audit remaining direct writers and prohibit bypasses in application code. The admin read-only field is a UI guard only, not a security boundary.

### Dispatch design constraint

A dispatch guard must not lock only the TableSession row. It must use the same Business → Table → QR → Session order as lifecycle writers, revalidate every active parent, and hold the relevant locks only across a bounded, database-local guest handler. Redis rate limiting, network calls, LLM calls, POS/payment calls and other external side effects must happen outside that row-lock window or be converted into a durable outbox workflow. Until the Business active-state writer gap and this transaction boundary are closed, the dispatch TOCTOU gate remains **not implemented**.


## 17. Business deactivation lifecycle implementation

The first supported Business deactivation path is now implemented on this branch:

- `DeactivateBusiness` application use case delegates to `DjangoBusinessLifecycleRepository`.
- The repository opens one database transaction and locks the Business root first, then all tenant Tables ordered by primary key, active QR credentials ordered by primary key, and active TableSessions ordered by primary key.
- It revokes active sessions, revokes active QR credentials, deactivates Tables, and finally marks the Business inactive before committing. This follows Business → Table → QR → Session and ensures a later reactivation is not exposed by this use case; previously issued table credentials cannot silently revive.
- Django Admin exposes a bulk action that calls this use case; the `is_active` field remains read-only in the edit form. Business profile serializers and update use cases do not expose `is_active`.
- Focused tests cover descendant revocation and repeat-deactivation fail-closed behavior.

### Remaining enforcement and validation

This does not make arbitrary direct ORM writes safe: a future `Business.save()`, `QuerySet.update(is_active=...)`, SQL script, or management command could still bypass the application use case. Supported application/admin writes must use the lifecycle boundary; direct low-level writes remain prohibited by convention until guarded at the persistence layer. A PostgreSQL concurrency test proving Business deactivation serializes against QR bootstrap/session issuance and the future guest dispatch guard is still required. Do not claim dispatch TOCTOU is closed or wire guest dispatch yet.


### PostgreSQL lock-race test added

`accounts.test_business_lifecycle.BusinessLifecyclePostgresConcurrencyTests` now holds the Business → Table locks through the existing TableContext repository in one thread, starts Business deactivation in another thread, verifies deactivation remains blocked until the first transaction releases the root lock, and then asserts the Business/Table/QR/Session descendants are inactive or revoked. The test skips non-PostgreSQL backends. This is test coverage added to the branch, not a claim that the latest CI has run; dispatch itself still has no transaction guard/race test.

## 18. Persistence guard for Business active state

The follow-up implementation closes the ordinary ORM bypass for `Business.is_active`:

- `Business.save()` rejects persisted active-state transitions. This includes accidental reactivation and direct model-save deactivation.
- `BusinessQuerySet.update()` rejects updates containing `is_active`, covering ordinary `QuerySet.update()` and `bulk_update()` paths that delegate to it.
- Migration `accounts.0018_guard_business_active_state` installs a PostgreSQL `BEFORE UPDATE OF is_active` trigger. Direct SQL updates are rejected unless the current transaction explicitly sets the transaction-local `eathub.business_lifecycle_write` setting. The trigger also makes reactivation irreversible, even inside the lifecycle write boundary.
- `DjangoBusinessLifecycleRepository` is the only current writer that sets the transaction-local marker; it does so after locking/revoking descendants and uses a narrowly scoped SQL update for the root row. The marker is transaction-local and is cleared automatically at transaction end.
- SQLite remains usable for local development/tests: model-save and QuerySet guards apply there, while the PostgreSQL trigger is installed only on PostgreSQL.

Focused tests now cover direct model-save rejection, QuerySet update rejection, PostgreSQL raw-SQL trigger rejection, irreversible reactivation, and the existing deactivation lifecycle/race behavior.

### Security boundary and limitations

The PostgreSQL trigger protects against accidental or unreviewed ORM/raw-SQL writes using the application's normal database connection. It is not a defense against a fully compromised database role that can execute arbitrary SQL and deliberately set the same custom transaction-local GUC. Production DB credentials must remain private to the application; privileged operators can still alter schema/triggers. The PostgreSQL trigger migration and exact-head CI must pass before this guard is considered validated. Guest dispatch TOCTOU, end-to-end QR bootstrap vs Business deactivation race, provider OAuth/JWKS, production ASGI composition, production adapter wiring and a real guest-safe capability remain open.

## 19. Guest dispatch-time TableSession lifecycle guard

The point-in-time active-session resolver is not sufficient for dispatch: a QR/session revocation or Business/Table deactivation could commit after context resolution and before a handler starts. The new `DjangoGuestTableSessionInvocationGuard` closes this window for bounded, database-only guest read handlers.

Execution contract:
- CapabilityDispatcher runs OAuth scope/policy checks and the configured rate limiter before entering the guard. No Redis/network call is made while lifecycle row locks are held.
- For `ANONYMOUS_CUSTOMER + TABLE_SESSION`, the dispatcher fails closed when the guard is absent and rejects guest writes. Guest writes require a separately designed transactional command/outbox flow.
- Guard takes a locator-only read to discover the persisted parent IDs, then locks and revalidates in canonical order: Business → Table → QR credential → TableSession.
- The Business must still be active; Table must belong to that Business and be active; QR must still belong to that Table and be unrevoked; TableSession must still belong to that QR, have an issued token projection, be unrevoked and unexpired.
- Expiry is checked after lock acquisition, so waiting on lifecycle locks cannot make an already expired session appear valid.
- The handler and output validation execute before the transaction exits. Revoke/deactivation therefore either wins first and prevents handler execution, or waits until the bounded handler finishes.
- The guard verifies the context's business/session IDs and the session-derived actor marker. No client or model argument is accepted as authority.

Safety boundary:
- The callback must be DB-only and bounded. Never perform LLM/network/POS/payment/messaging calls, queue publishing, or other external effects while locks are held.
- The current guest dispatcher path only permits READ capabilities. Write handlers remain disabled until state mutation, idempotency and audit can be made transactionally consistent with an outbox.
- Audit recording still occurs after the guarded callback; the guard does not claim atomic audit/write semantics.
- The guard adapter and PostgreSQL race tests are implemented, but the production MCP ASGI composition has not yet wired this guard into its actual dispatcher instance. Keep the production route unmounted until that composition, a real guest-safe menu handler, OAuth/JWKS provider and operational gates are completed.

Tests:
- Unit coverage verifies the dispatcher fails closed without a guest guard and delegates guarded guest calls when one is supplied.
- Django coverage verifies active context, revoked session, and cross-business mismatch.
- PostgreSQL TransactionTestCase races verify revocation blocks while a guest handler owns the lifecycle locks, and a revocation that wins first prevents handler invocation.

## 20. Django MCP adapter composition wiring

`mcp_sdk_spike.django_adapter_composition.build_django_mcp_capability_adapter` now composes the capability dispatcher with:
- `DjangoGuestTableSessionInvocationGuard` (mandatory; no optional bypass in this composition);
- `DjangoAuditSink`;
- `DjangoIdempotencyStore`;
- `CapabilityPolicy` and the canonical JSON Schema validator;
- an explicitly supplied rate limiter, or the Redis adapter built from explicit Django settings;
- the provider-neutral trusted OAuth context factory and explicit MCP publication allow-list.

The factory does not select an OAuth vendor, implement JWT/JWKS validation, issue guest access tokens, mount an ASGI route, or enable production traffic. The provider-neutral token validator and member resolver remain injected contracts. The MCP ASGI wrapper remains an isolated harness, not the production `EatHub.asgi` entrypoint.

A composition test asserts the Django dispatcher cannot be constructed through this factory without the lifecycle guard and durable audit/idempotency adapters. The factory can be tested with an injected rate limiter; the default Redis path still requires explicitly configured Redis URL and per-class policies and fails closed otherwise.

This closes the dependency-wiring gap for the isolated Django adapter factory only. It does not close OAuth provider integration, real guest menu capability, production ASGI routing, Redis live integration, or deployment gates.


## 21. Guest menu search capability — first real DB-only read

The guest menu read is implemented as the canonical `menu.search_items@1.0.0` capability in `products.capabilities.menu_search`.

- Actor: `ANONYMOUS_CUSTOMER` only.
- Tenant mode: `TABLE_SESSION`; business and session IDs are taken only from the trusted `ExecutionContext`.
- Effect/risk: bounded `READ` / `LOW`; no write, consent or confirmation semantics are implied.
- Disclosure purpose: `customer_menu_browsing`.
- Input is limited to optional query (100 chars), category (80 chars), and page limit (1–20). The handler accepts no business, table, session, price, availability or customer identifiers.
- The Django repository filters by the trusted business ID, active Business, same-business active Menu, and available MenuItem. It returns at most limit+1 rows to derive `has_more` without an unbounded count query.
- The output is a minimal menu projection: item/menu identifiers and names, category, description, server-stored price string and optional image URL. No internal product/recipe links or inventory data are exposed.
- The Django dispatcher composition enforces rate limit, audit and guest lifecycle guard. The guard holds Business → Table → QR → TableSession locks while the bounded DB-only handler executes. Revoked/expired/deactivated context fails closed.
- `build_guest_menu_capability_registry` explicitly registers this implemented capability; there is no import-time global registration and the MCP publication allow-list must still opt in to expose it.

Focused tests cover available-only filtering, tenant isolation, search/category filtering, bounded pagination, missing tenant context, guarded dispatcher execution and revoked-session rejection. Exact-head CI remains the authority for test status. This does not mount the production ASGI route, provide OAuth/JWKS verification or guest token issuance, validate live Redis, or enable guest writes.

 
## 22. Guest menu MCP publication composition

The `build_guest_menu_mcp_capability_adapter(...)` helper in `mcp_sdk_spike.django_adapter_composition` now composes the explicit guest menu registry with the canonical MCP publication mapping `menu.search_items → menu.search_items@1.0.0`. It supplies the fixed `customer_menu_browsing` disclosure purpose and still requires caller-provided token validator, principal resolver, issuer, audience, client allow-list, OAuth scope policy and rate limiter.

The adapter publishes only the allow-listed definition marked `IMPLEMENTED`; all calls still pass through the canonical Dispatcher and mandatory guest lifecycle guard. This makes the menu tool available from a locally composed MCP Server when supplied with test dependencies. It does not issue tokens, select an OAuth vendor, mount the ASGI route, or constitute a production-ready MCP endpoint. Production route and live provider/Redis/host validation remain blocked.
