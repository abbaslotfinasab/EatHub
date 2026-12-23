# ADR-016: Versioned Restaurant Tax Policy Configuration

- Status: Proposed — configuration boundary and logical data model approved; implementation requires separate review
- Date: 2026-12-23
- Related: ADR-009, ARCH-07.08, Business currency configuration (PR #462), Order currency snapshot (PR #463)

## Context

EatHub V1 uses tax-exclusive menu prices and calculates tax while creating an immutable customer Quote. Tax category, applicable rate, jurisdiction, order-type treatment, rounding mode and rounding precision must be explicit. A missing value is not a zero rate. The quote must remain reproducible after a restaurant changes its tax configuration.

Business currency is independently configured per restaurant. Currency and tax policy are related during money calculation but are separate configuration concerns: currency must not be inferred from tax jurisdiction, and tax jurisdiction must not be inferred from currency, locale, phone number, IP address or channel.

## Decision

### 1. Restaurant-owned policy scope

- Each Business has an explicitly configured tax-policy scope. It identifies the jurisdictional context required to select and validate the restaurant's tax rules.
- The jurisdiction value is explicit configuration, not inferred from the restaurant's currency, address text, customer location, IP address or AI model.
- The policy is scoped to one Business. EatHub does not provide a global default tax policy.
- Restaurant operators are responsible for supplying rates and classifications verified for their business and jurisdiction. EatHub validates structure and supported arithmetic; it does not claim to make a legal tax determination.

### 2. Immutable policy versions

- A tax policy is versioned per Business using a monotonically increasing version.
- A published version is immutable. Editing a published policy creates a new draft/version; it never rewrites the policy used by an earlier Quote.
- A version has an explicit lifecycle (draft, published, retired) and effective interval. Publication must reject overlapping or ambiguous active versions for the same Business and applicable scope.
- Every publish/retire action records the authenticated operator, timestamp, prior version, new version and an audit reason. Only an authorized restaurant owner/operator with a dedicated tax-configuration permission may publish.
- Draft or incomplete policies are not eligible for Quote calculation. A policy becomes usable only after all required validation succeeds and an authorized operator explicitly publishes it.

### 3. Tax categories and menu assignment

- Each orderable MenuItem must have an explicit, server-owned tax-category assignment before it can be quoted.
- Each published policy defines the treatment for every category it supports. A category treatment is explicitly one of taxable (with a configured non-negative decimal rate) or exempt/zero-rate (explicitly configured).
- Missing category assignment, unknown category, missing rate, or missing treatment is a configuration error. It must not be treated as zero tax.
- Tax category and rate are never accepted as authoritative values from an LLM, customer, client or channel adapter.
- A category change or policy change affects future Quotes only. Existing Quotes retain their immutable calculation snapshot.

### 4. Order-type-specific treatment

- A category's base treatment may apply to an order type only when the policy explicitly declares the order type(s) to which it applies.
- An order-type-specific override is a complete, explicit treatment for that category and order type, not a partial or implicit rate substitution.
- If the requested order type has neither an explicitly applicable base treatment nor an explicit override, Quote creation fails closed.
- The resolver must return one unambiguous treatment for each line. Conflicting matches, overlapping effective intervals or ambiguous overrides are configuration errors.

### 5. Rounding configuration and calculation order

- Every applicable tax treatment explicitly defines a supported rounding mode and rounding precision. These are policy fields, versioned with the tax treatment; they are not EatHub-wide constants.
- The implementation must use a closed allow-list of supported decimal rounding modes and validate precision bounds. It must not rely on language, database, framework or provider defaults.
- Missing, ambiguous or unsupported jurisdiction, rounding mode or precision blocks Quote creation. No implicit HALF_UP, HALF_EVEN, currency-scale or runtime default is permitted.
- V1 calculation order is fixed:
  1. Resolve trusted Business currency and the applicable published tax-policy version.
  2. Validate every line's explicit category and applicable treatment.
  3. Apply server-owned item-specific discounts and the approved order-level discount allocation.
  4. Aggregate post-discount taxable bases by distinct applicable tax treatment.
  5. Calculate tax once for each treatment aggregate.
  6. Round each aggregate tax once using that treatment's configured mode and precision.
  7. Sum the line bases, allocated discounts and rounded treatment taxes into the final Quote totals.
- The existing two-decimal order/menu amount storage path only supports currencies with a two-digit ISO-4217 minor-unit exponent. Zero- and three-minor-unit currencies remain blocked from order/Quote creation until the full precision path is upgraded. Tax-policy precision must also be compatible with the supported money representation; unsupported precision fails closed.
- Cash payment rounding, payment tender denominations and settlement adjustments are separate concerns and are not part of tax rounding in this ADR.

### 6. Quote snapshot and auditability

An immutable Quote must snapshot enough data to reproduce the displayed amount without consulting mutable current policy, including:

- Business ID and currency code;
- tax-policy ID and immutable version;
- jurisdiction/scope identifier and effective timestamp used for resolution;
- for each line: menu item identity/name snapshot, quantity, unit/base amount, tax-category identifier and resolved treatment;
- applicable rate, explicit taxable/exempt classification, order-type override identity where used;
- rounding mode and precision for each distinct treatment;
- discount allocation and calculation-policy version;
- post-discount taxable base and unrounded/rounded aggregate tax values;
- final subtotal, discount, tax breakdown and total;
- quote schema/calculation version, creation/expiry timestamps and canonical digest.

Sensitive operator notes or registration identifiers must not be exposed in customer-facing tool output. The customer sees the tax breakdown and final total, not internal configuration metadata.

### 7. Failure behavior

Quote creation must fail closed for any of the following:

- no published policy effective at the quote timestamp;
- missing or ambiguous jurisdiction/scope;
- missing menu-item tax category or unknown category;
- missing, conflicting or unsupported rate/treatment;
- unconfigured order-type applicability;
- missing or unsupported rounding mode/precision;
- incompatible currency or money precision;
- overlapping/ambiguous policy versions or treatments.

Errors must identify the configuration class safely and include a correlation ID, without leaking private operator data. The system must not silently omit tax, substitute a zero rate, or fall back to a previous policy when the current applicable policy is invalid.

## Consequences

- Restaurant tax configuration needs an owner-authorized, audited management capability and persistence model; neither is implemented by this ADR.
- Menu-item tax-category assignment must be represented as server-owned domain data.
- Quote calculation must resolve one immutable policy version and snapshot its effective treatment.
- Policy publication requires validation and concurrency control so a Quote sees one coherent version.
- Tax-policy changes do not mutate existing Orders or Quotes.
- Tests must cover missing/incomplete configuration, overlapping versions, order-type resolution, explicit exemptions, policy publication authorization, immutable historical Quotes, decimal rounding modes/precision, currency compatibility and concurrent publish/quote behavior.

## Not decided here

- Specific tax rates, category catalogs, legal treatment by country/region, tax registration identifiers and filing obligations.
- Which rounding mode/precision is legally applicable in any jurisdiction. These must be configured and reviewed per restaurant; this ADR deliberately chooses no universal mode.
- Exact user interface, REST/MCP tool names, database schema, migration strategy, rollout sequencing or production activation.
- Tax reporting, accounting exports, tax remittance, payment cash rounding and external tax-provider integrations.

No runtime behavior, schema change, migration, production route, policy publication, deployment or activation is authorized by this ADR alone.


## Proposed logical data model (implementation-neutral)

The following is the minimum domain boundary for a later implementation PR. It defines ownership and invariants, not a commitment to these exact Django class names or table names.

### Business tax profile

One profile per Business, owned by the restaurant:

- `business_id`: unique tenant owner/reference.
- `jurisdiction_code`: explicit normalized jurisdiction identifier from a reviewed registry (country plus any required subdivision/municipality dimensions); never inferred from currency or free-form address.
- `tax_registration_reference`: optional protected/private value where the jurisdiction requires it; never exposed in customer-facing capability output or routine logs.
- `configured_at`, `configured_by`, and audit metadata.

The profile identifies the jurisdictional scope. It does not itself contain mutable rates. A jurisdiction change requires an explicit reviewed profile update and a newly published policy version; it must not rewrite existing Quotes.

### Tax category

A stable Business-scoped classification assigned to MenuItems:

- `id`, `business_id`, `code`, `display_name`, `is_active`, audit timestamps.
- Unique `(business_id, code)`; category ownership must match the MenuItem's Business.
- MenuItem's category reference is nullable during migration for legacy compatibility, but a MenuItem without an active category is not quoteable.
- Category identity/code should not be repurposed for a different legal treatment. Retire rather than delete categories referenced by historical policy versions or quotes.

### Tax policy version

An immutable, Business-owned published ruleset:

- `id`, `business_id`, `version` (monotonically increasing and unique per Business).
- `jurisdiction_code` snapshot, `status` (draft/published/retired), `effective_from`, optional `effective_to`.
- `created_by`, `published_by`, `published_at`, `retired_at`, change reason and audit metadata.
- At most one applicable published version may resolve for a Business and quote timestamp. Overlap or a gap means no unambiguous policy and blocks Quote creation.
- Published content is immutable. A correction is a new version, not an update to a published row.

### Tax treatment

A policy-version child row defining one category for one explicit order type:

- `policy_version_id`, `tax_category_id`, `order_type` (one concrete supported order type; no implicit wildcard).
- `treatment_kind` (taxable or exempt), `rate` (required non-negative decimal for taxable; explicitly zero/absent only under the exempt representation).
- `rounding_mode` and `rounding_precision`, explicitly set and validated for the jurisdiction/treatment.
- Unique `(policy_version_id, tax_category_id, order_type)`; a policy cannot contain duplicate or ambiguous treatments for the same resolution key.
- Database checks enforce valid enum values and basic numeric bounds; application/domain validation enforces jurisdiction-specific supported modes, precision and legal/configuration completeness.
- If the requested order type has no exact treatment row, resolution fails. No default treatment or fallback to another order type.

This explicit key avoids an implicit "all order types" rule. If the product later needs shared templates, they must be expanded into concrete validated treatment rows at publication time, not interpreted dynamically at quote time.

### MenuItem assignment

- Add a nullable FK from MenuItem to the stable TaxCategory identity for migration compatibility.
- Enforce same-Business ownership in the canonical menu-item application service and repository; do not trust a client-supplied category/business pair.
- Category changes affect future Quotes only. A quoteable item must resolve to exactly one category and one treatment for the requested order type.

### Quote snapshot

When the Quote aggregate is implemented, it must persist a complete immutable calculation snapshot rather than relying only on foreign keys to mutable menu/category data:

- Quote header: Business, currency code, policy version, jurisdiction, order type, calculation/schema version, timestamp, expiry, digest.
- Per-line snapshot: MenuItem identity and display snapshot, quantity, unit/base amount, category code/identity, applied treatment identity, rate/exempt state, pre/post-discount taxable base.
- Per-treatment aggregate: grouping key, rounding mode/precision, aggregate taxable base, unrounded tax, rounded tax.
- Discount allocation records and deterministic tie-break evidence.
- Final subtotal, discount, tax breakdown and total.

Foreign keys to policy/category records support traceability, while the copied immutable snapshot remains the source for rendering, consent digest and replay after policy/category/menu changes.

### Cross-module boundaries

- The Business profile and tax policy are owned by the Accounts/Business configuration domain; stable tax categories and MenuItem assignment are owned by Products/Menu.
- A dedicated Tax Policy domain/application package should own policy publication, resolution and calculation rules. The Quote application service calls that canonical domain service.
- Purchase invoice `tax_percent`/`tax_amount` remain procurement accounting data. They are not a source of customer menu tax policy or customer Quote calculation.
- MCP/REST/channel adapters expose only authorized configuration operations and call canonical application services. They do not calculate tax or accept authoritative rates.
- A future implementation must decide exact module placement and dependency direction in a separate code-level architecture review before creating migrations.

## Migration and rollout constraints

- Existing Businesses receive no guessed jurisdiction, category, rate or policy. They remain unable to create tax-inclusive customer Quotes until explicitly configured.
- Existing MenuItems remain category-unassigned until a restaurant operator maps them; no bulk default category is applied.
- Existing Orders/Quotes are not backfilled with inferred tax policy.
- Policy/category setup must be available and validated before enabling Quote creation for a Business.
- Database constraints and application validation must be tested on PostgreSQL, including concurrent publication and Quote resolution.
- The model design does not authorize implementation, migration application, data backfill, route mounting, policy publication or production activation.


## Tax Policy management lifecycle contract

This section defines the required application operations and authorization boundary. Exact REST/MCP names and wire schemas are intentionally deferred to a separate capability contract.

### Operations

| Operation | Purpose | Authorization / effect |
|---|---|---|
| Create draft | Create the next Business-owned draft version from an explicit jurisdiction/profile and supplied policy content | Active Business Owner with dedicated tax-policy management permission; write, idempotent |
| Update draft | Replace or edit draft category treatments and effective interval | Same Owner permission; write, idempotent; draft only |
| Validate draft | Run deterministic structural, domain, jurisdiction-registry and temporal validation; return bounded field-level errors | Owner or explicitly granted tax-policy reviewer; read-only, no publication |
| Publish draft | Atomically publish one fully valid version for a declared effective interval | Owner-only dedicated permission; high-risk, explicit confirmation and idempotency |
| Retire version | Close future applicability or mark a superseded version retired without changing its published content or historical Quote snapshots | Owner-only dedicated permission; high-risk, explicit confirmation and idempotency |
| Get/list policy versions | Read current and historical versions, lifecycle metadata and validation state | Active member with explicit tax-policy view permission; tenant-scoped, bounded pagination |

No operation may accept Business ID, actor ID, Owner role, publication actor or audit actor as trusted client input. The authenticated actor and active Business membership are resolved server-side; the Business comes only from verified tenant context. Account-level membership discovery must not grant access to tax-policy contents.

### Draft rules

- A draft is editable and is never used for Quote calculation.
- Creating a draft allocates a monotonically increasing Business-local version number under a Business row lock. Version numbers are never reused, including after draft abandonment.
- A draft must belong to exactly one Business and one explicit jurisdiction/profile revision.
- Draft updates use optimistic concurrency through an expected revision or equivalent. A stale edit fails without overwriting newer changes.
- Validation is repeatable and side-effect-free. Its result is tied to the exact draft revision/digest; any subsequent edit invalidates the previous validation result.
- Incomplete drafts may be saved, but cannot be published. Validation errors must be bounded, structured and safe to show to the authorized operator.

### Publish rules

- Publish requires a current valid validation result for the exact draft revision/digest, an explicit effective-from timestamp, and an explicit confirmation challenge bound to the Business, draft/version, revision/digest and effective interval.
- The confirmation must be approved by the authenticated Owner actor; a model-generated statement, tool call, Elicitation response or client flag is not approval evidence.
- Publication revalidates the draft under transaction and locks the Business and target draft in a deterministic order. It rechecks active membership, Owner role, live permission, draft state/revision/digest, confirmation binding, idempotency scope and temporal conflicts before changing state.
- Publication is atomic: either the version becomes published and the audit/idempotency records commit together, or nothing changes.
- A published version's tax content, jurisdiction snapshot, effective-from, rates, category mappings, order-type applicability and rounding configuration are immutable. Corrections require a new version.
- For a scheduled successor, the prior version's effective-to boundary may be closed as part of the same serialized publication transition. That boundary adjustment is lifecycle metadata only; it cannot change the prior version's tax content or any Quote snapshot.
- The resolver uses half-open effective intervals [effective_from, effective_to). At any instant there must be exactly one applicable published version for the requested Business/scope. A gap or overlap fails closed.
- The system must not silently activate a draft or publish immediately merely because no prior version exists. Effective-from is explicit and confirmation-bound.

### Retire rules

- Retirement is a lifecycle transition, not deletion and not an edit to tax content. It records actor, timestamp, reason and audit event.
- A version that has already been used by a Quote remains retained and resolvable for historical explanation/reproduction, even after it is no longer current.
- Retirement cannot make a past Quote invalid or change the tax amount shown/consented to.
- A currently effective version cannot be retired if that would leave a time interval with no applicable policy for future Quote creation. The operator must publish a valid successor or explicitly close the effective interval at a future boundary.
- A version referenced by Quotes or audit records cannot be hard-deleted. Drafts may be abandoned through a soft lifecycle state; version numbers and audit history remain.

### Authorization and audit

- Introduce dedicated permission codes for tax-policy view/manage/publish rather than reusing business.profile.update or broad employee-management permissions.
- Only the system Owner role receives publish/retire permission by default. Delegation to another role must be explicit, reviewed and separately grantable; no automatic inheritance from generic staff permissions.
- All writes are tenant-scoped, authenticated, RBAC-checked, idempotent and audited. Publish/retire are high-risk confirmation-only operations.
- Audit events record Business, policy/version, prior and resulting lifecycle state, actor, timestamp, reason, request/correlation ID, idempotency key digest and confirmation evidence reference. Never log secret material or protected registration identifiers.
- Read operations expose only the minimum policy information required for the authorized operator; customer-facing Quote responses expose tax breakdowns, not internal management/audit metadata.

### Concurrency and failure behavior

- All version allocation, publish, successor-boundary adjustment and retirement operations serialize on the same Business row lock used by other Business lifecycle mutations. Lock order is Business first, then policy/draft rows, then treatment rows.
- Quote policy resolution must read one coherent published version. It must not observe a partially published policy or combine treatments from multiple versions.
- Concurrent publication attempts for the same Business are serialized; a stale second publisher must re-read and revalidate the current state and fail with a conflict if its confirmation or effective interval is no longer valid.
- Unique constraints protect (business_id, version) and (policy_version_id, tax_category_id, order_type). PostgreSQL temporal/exclusion enforcement or an equivalent transactionally serialized invariant must prevent overlapping published intervals for the same Business/jurisdiction scope.
- Validation, permission, stale revision, temporal conflict, expired confirmation, replay mismatch or missing idempotency evidence must fail without partial publication.
- A retry with the same idempotency scope and canonical payload returns the original completed result only after current actor/tenant authorization is rechecked. Reusing the key with a different payload is rejected.

### Minimum acceptance tests for the later implementation

- Cross-tenant read/write/publish/retire attempts are denied even when IDs are guessed.
- Non-Owner members cannot publish or retire; generic profile-update permission does not imply tax-policy permission.
- Draft create/update/validate and optimistic revision conflict behavior.
- Invalid/incomplete draft cannot publish; edits invalidate prior validation.
- Publish requires explicit authenticated confirmation bound to exact revision and effective interval.
- Concurrent version allocation and concurrent publication serialize correctly on PostgreSQL.
- Overlapping intervals, ambiguous jurisdiction scope and gaps are rejected.
- Scheduled successor publication closes the previous interval atomically without mutating its tax content.
- Retired/past versions remain available to historical Quote readers; no hard deletion of referenced versions.
- Idempotent retry, mismatched key reuse, expired/stale confirmation and permission revocation are handled safely.
- Audit event and policy state commit or roll back together.
- Quote resolution under concurrent publish sees either the prior complete version or the successor complete version, never a mixture.


## Proposed MCP capability contract (version 1)

The following is the proposed external capability boundary for implementation review. It does not assert that these tools, OAuth scopes or permission codes already exist in runtime code.

### Capability inventory

| Tool | Effect / risk | Tenant source | Required OAuth scope | Required EatHub permission |
|---|---|---|---|---|
| tax_policy.get_profile | Read / low | Verified tenant context | tax:policy:read | tax.policy.view |
| tax_policy.list_versions | Read / low | Verified tenant context | tax:policy:read | tax.policy.view |
| tax_policy.get_version | Read / low | Verified tenant context | tax:policy:read | tax.policy.view |
| tax_policy.create_draft | Write / medium | Verified tenant context | tax:policy:manage | tax.policy.manage |
| tax_policy.update_draft | Write / medium | Verified tenant context | tax:policy:manage | tax.policy.manage |
| tax_policy.validate_draft | Read-only / low | Verified tenant context | tax:policy:manage | tax.policy.manage |
| tax_policy.publish | Confirmation-only / high | Verified tenant context | tax:policy:publish | tax.policy.publish |
| tax_policy.retire | Confirmation-only / high | Verified tenant context | tax:policy:publish | tax.policy.publish |

Both OAuth scope and live EatHub RBAC permission are required; neither substitutes for the other. The OAuth scope limits what the connected client may request, while RBAC determines what the current actor may do in this Business. Owner receives manage and publish permissions by default. A delegated operator may receive manage only; publish/retire remains Owner-only in V1. View is separately grantable to an active member. No account-level token or tenantless context may invoke these tools.

These are proposed granular scopes. The current OAuth issuer/client provisioning must explicitly add and test them before the tools can be issued to clients. Until that dependency is complete, the capabilities remain unavailable; do not broaden a generic read scope or silently map an unrelated business-profile scope.

### Common transport and validation rules

- Every tool has a closed JSON input schema with additionalProperties false, bounded strings/arrays/page sizes and a bounded output allowlist.
- No tool accepts business_id, actor_id, owner_id, role names, permission claims, audit actor, published-by identity or confirmation approval booleans. Tenant and actor are server-resolved.
- All mutation tools require an HTTP/MCP transport idempotency key in the authenticated request context. It is not accepted as a business payload field. Same key + same canonical request replays the prior result after current authorization is rechecked; same key + different request is rejected.
- Use canonical application services for every operation. MCP adapters perform transport/schema mapping only; no policy validation, tax arithmetic, permission inference or database writes inside the adapter.
- Use stable machine-readable errors: TENANT_CONTEXT_REQUIRED, PERMISSION_DENIED, OAUTH_SCOPE_INSUFFICIENT, RESOURCE_NOT_FOUND, VALIDATION_FAILED, STALE_REVISION, POLICY_STATE_CONFLICT, EFFECTIVE_INTERVAL_CONFLICT, CONFIRMATION_REQUIRED, CONFIRMATION_EXPIRED, IDEMPOTENCY_CONFLICT, UNSUPPORTED_CONFIGURATION. Error details must not disclose another tenant's resource existence or protected registration data.

### Tool input/output contracts

#### 1. tax_policy.get_profile

Input: empty object.

Output allowlist:
- configured: boolean.
- jurisdiction_code: normalized code or null when unconfigured.
- profile_revision: integer.
- updated_at: timestamp or null.

Never return protected tax-registration references, private operator notes or audit actor identifiers.

#### 2. tax_policy.list_versions

Input:
- cursor: optional opaque cursor.
- limit: optional integer, default 20, range 1..50.
- status: optional enum draft | published | retired | abandoned.
- include_validation_summary: optional boolean, default false.

Output:
- items[]: version_id, version, status, jurisdiction_code, effective_from, effective_to, revision, created_at, published_at (nullable).
- next_cursor: opaque string or null.

No unbounded history retrieval. Cursor is tenant-bound and must not be reusable across Business contexts.

#### 3. tax_policy.get_version

Input:
- version: positive Business-local version number.

Output:
- Version metadata and bounded category/order-type treatments.
- Draft may include its editable revision and content digest.
- Published/retired versions are returned read-only.
- No protected registration reference or internal audit payload.

A version number is resolved only within the trusted current Business; a caller cannot select another tenant by supplying a global ID.

#### 4. tax_policy.create_draft

Input:
- jurisdiction_code: explicit normalized supported code.
- effective_from: explicit RFC 3339 timestamp with offset.
- change_reason: 1..500 characters.
- treatments[]: 1..100 entries, each with category_code, concrete order_type, treatment_kind, and corresponding treatment fields.
- For taxable: required decimal-string rate, rounding_mode from the reviewed allow-list and integer rounding_precision within the supported bound.
- For exempt: explicit exemption kind and explicit rounding configuration as required by the jurisdictional policy contract; never infer exemption from a missing rate.

Output: version, version_id, status=draft, revision, content_digest.

The server allocates the next Business-local version under lock. Client-supplied version numbers, policy IDs, actor IDs and publication metadata are rejected.

#### 5. tax_policy.update_draft

Input:
- version: positive Business-local version number.
- expected_revision: positive integer.
- change_reason: 1..500 characters.
- jurisdiction_code, effective_from, effective_to (nullable) and treatments[]: complete replacement of the editable draft content, subject to the same bounds as create.

Output: version, status=draft, incremented revision, new content_digest.

Use complete replacement in V1 rather than ambiguous partial nested patches. A stale revision fails with STALE_REVISION; published/retired versions reject edits. Every accepted edit invalidates all prior validation evidence.

#### 6. tax_policy.validate_draft

Input:
- version: positive Business-local version number.
- expected_revision: positive integer.

Output:
- valid: boolean.
- validated_revision: integer.
- content_digest: digest of the exact validated content.
- errors[]: bounded entries with code, path, and safe message.
- warnings[]: bounded entries with code, path, and safe message.

Validation is read-only and does not publish or reserve an effective interval. A successful result is evidence only for the exact revision/digest; publish must revalidate under transaction.

#### 7. tax_policy.publish

Input:
- version: positive Business-local version number.
- expected_revision: positive integer.
- content_digest: digest returned by validation.
- effective_from: explicit RFC 3339 timestamp with offset.
- change_reason: 1..500 characters.

Output is a confirmation preparation result only:
- confirmation_required: true.
- challenge_locator: opaque locator.
- expires_at: timestamp.
- summary: bounded display-safe summary containing Business display name, version, effective-from and digest prefix.

The server creates a confirmation challenge bound to the exact Business, actor, policy/version, revision, digest, effective interval, canonical operation payload and idempotency scope. It does not publish. The authenticated EatHub confirmation endpoint performs final live authorization, transactional revalidation, publication, audit and idempotency commit after Owner approval. Approval by a different actor, stale revision, changed digest, expired challenge or changed temporal conflict fails closed.

#### 8. tax_policy.retire

Input:
- version: positive Business-local version number.
- expected_revision: positive integer.
- effective_to: explicit RFC 3339 timestamp with offset, required to close future applicability.
- change_reason: 1..500 characters.

Output is a confirmation preparation result only:
- confirmation_required: true.
- challenge_locator: opaque locator.
- expires_at: timestamp.
- summary: bounded display-safe summary with version and effective-to.

Retirement execution occurs only through the authenticated confirmation endpoint. It cannot delete the version or rewrite historical Quote snapshots. The executor rejects a transition that creates a gap in future policy coverage unless the Business explicitly closes policy availability at that boundary as an authorized lifecycle action.

### Confirmation and audit execution contract

- Confirmation challenge creation is a preparation operation, not approval and not execution.
- The authenticated approval endpoint must bind the evidence to the exact capability, Business, actor, version, revision, digest, effective boundary, canonical payload and idempotency key.
- At execution time, re-check active membership, Owner role, dedicated permission, OAuth/client authorization context where applicable, challenge expiry/consumption, draft/version state, revision/digest, policy validity and effective-interval conflicts.
- Lock order: Business row, target policy/version row, treatment rows, then confirmation/idempotency/audit records according to the established confirmation service's lock protocol. Avoid introducing a conflicting lock order.
- Policy state transition, prior-version boundary adjustment, completed idempotency result and audit event commit in one database transaction.
- Confirmation GET/retry is read-only; it never executes publication or retirement.
- Audit event records operation, Business, version, previous/new state, actor, timestamp, reason, request/correlation ID, idempotency digest and confirmation evidence reference. Do not include private registration data or raw confirmation secrets.

### OAuth and rollout dependency

The proposed scopes tax:policy:read, tax:policy:manage and tax:policy:publish require explicit updates to the OAuth server's allowed scope registry, client provisioning projection, issuance/refresh validation and integration tests. A scope must be allowed by both the client registration and the member-token issuer. The existing member-token single-scope restriction may be retained initially by issuing one narrow scope per client connection; do not assume multiple scopes are currently supported. This ADR does not promote OAuth dependencies or activate any production route.

### Implementation sequence and gates

1. Confirm dedicated permission codes and Owner default grants; add migration and cross-tenant/RBAC tests.
2. Implement TaxProfile, TaxCategory, TaxPolicyVersion and TaxTreatment persistence plus PostgreSQL constraints and immutable-published enforcement.
3. Implement canonical draft create/update/validate application services and version allocation/revision tests.
4. Implement publish/retire confirmation payload validators, summaries and atomic executors using the existing confirmation evidence lifecycle.
5. Implement read/list MCP adapters and mutation preparation adapters with exact allowlists.
6. Extend OAuth scope provisioning/issuance/refresh tests and production-shaped composition allowlists.
7. Run PostgreSQL concurrency, idempotency, confirmation replay, audit rollback, historical Quote and temporal interval tests.
8. Keep MCP publication and production activation separate: implementation, adapter tests, production-shaped composition tests and production enablement are independent gates.

No capability, permission, OAuth scope, schema, migration, production route, policy publication, deployment or activation is created by this documentation change.
