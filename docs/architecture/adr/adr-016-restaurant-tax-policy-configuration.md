# ADR-016: Versioned Restaurant Tax Policy Configuration

- Status: Proposed — configuration boundary approved; implementation requires separate review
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
