# Capability Contract Schemas — v1

This directory contains proposed JSON Schema Draft 2020-12 contracts for the first canonical EatHub capability catalogue.

## Files

- `capability-contracts.schema.json`: shared primitives for invocation, metadata, pagination, money, and normalized errors.
- `capability-io-contracts.schema.json`: input and output DTO schema references for the 13 initial customer-facing/public capabilities.

## Validation baseline

A schema validation job should, when implementation begins:
1. Parse both files as JSON.
2. Validate each schema against JSON Schema Draft 2020-12.
3. Resolve every local `$ref`.
4. Validate positive, negative, boundary and unknown-field fixtures for every capability input/output.
5. Pin fixtures to capability major version and run them for every adapter.

At this design stage, the files have been parsed as JSON and every internal `$ref` in the IO catalogue has been checked for resolution. A runtime schema validator and contract test suite are not yet implemented.

## Important boundaries

- These files describe contracts; they do not register or enable runtime capabilities.
- Internal Actor Context, Tenant Context, permission decisions and channel authentication are deliberately not caller-supplied schemas.
- No final REST path or MCP tool name is prescribed here. Wire-level adapters map to canonical capability IDs.
- The schemas do not authorize a database migration, API exposure, deployment or production change.
- Provider-specific fields must not be added to canonical schemas unless they represent a genuinely provider-neutral business concept.

See the parent architecture documents for naming, metadata, policy, compatibility, deprecation and adapter-conformance rules.
