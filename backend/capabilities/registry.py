from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from capabilities.types import (
    Availability, CAPABILITY_ID_PATTERN, ConfirmationMode, Effect,
    IdempotencyMode, Risk, SEMVER_PATTERN, TenantMode, ActorType,
    GuestWriteMode, CapabilityError,
)


CapabilityHandler = Callable[[Mapping[str, Any], Any], Mapping[str, Any]]


@dataclass(frozen=True)
class CapabilityDefinition:
    capability_id: str
    version: str
    summary: str
    description: str
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any]
    handler: CapabilityHandler
    allowed_actor_types: frozenset[ActorType]
    tenant_mode: TenantMode
    effect: Effect = Effect.READ
    risk: Risk = Risk.LOW
    required_scopes: frozenset[str] = frozenset()
    confirmation: ConfirmationMode = ConfirmationMode.NONE
    idempotency: IdempotencyMode = IdempotencyMode.NOT_APPLICABLE
    requires_consent: bool = False
    data_classification: str = "public"
    allowed_disclosure_purposes: frozenset[str] = frozenset()
    rate_limit_class: str = "default"
    availability: Availability = Availability.PROPOSED
    # Opt-in only for bounded, synchronous, database-only TableSession writes.
    guest_write_mode: GuestWriteMode = GuestWriteMode.DISABLED

    def __post_init__(self):
        if not CAPABILITY_ID_PATTERN.fullmatch(self.capability_id):
            raise ValueError("Capability ID must be a canonical, dot-separated identifier.")
        if not SEMVER_PATTERN.fullmatch(self.version):
            raise ValueError("Capability version must use semantic MAJOR.MINOR.PATCH.")
        if not self.summary.strip() or not self.description.strip():
            raise ValueError("Capability summary and description are required.")
        if not callable(self.handler):
            raise ValueError("Capability handler must be callable.")
        if not self.allowed_actor_types:
            raise ValueError("At least one actor type must be explicitly allowed.")
        if not self.allowed_disclosure_purposes:
            raise ValueError("At least one disclosure purpose must be explicitly declared.")
        if not self.rate_limit_class:
            raise ValueError("A rate-limit class is required.")
        if self.effect == Effect.WRITE and self.idempotency == IdempotencyMode.NOT_APPLICABLE:
            raise ValueError("Write capabilities must declare idempotency semantics.")
        if self.guest_write_mode == GuestWriteMode.DATABASE_ONLY:
            guest_actors = frozenset({ActorType.ANONYMOUS_CUSTOMER, ActorType.CUSTOMER})
            if (
                self.tenant_mode != TenantMode.TABLE_SESSION
                or self.effect != Effect.WRITE
                or self.risk != Risk.MEDIUM
                or self.confirmation != ConfirmationMode.NONE
                or self.idempotency != IdempotencyMode.REQUIRED
                or not self.allowed_actor_types
                or not self.allowed_actor_types.issubset(guest_actors)
            ):
                raise ValueError(
                    "Database-only guest writes require medium-risk, idempotent, "
                    "unconfirmed TableSession capabilities for customer actors only."
                )


class CapabilityRegistry:
    """In-memory, explicit allow-list. Nothing is registered by import side effects."""

    def __init__(self):
        self._definitions: dict[tuple[str, str], CapabilityDefinition] = {}

    def register(self, definition: CapabilityDefinition) -> None:
        key = (definition.capability_id, definition.version)
        if key in self._definitions:
            raise ValueError(f"Capability already registered: {key[0]}@{key[1]}")
        self._definitions[key] = definition

    def resolve(self, capability_id: str, version: str) -> CapabilityDefinition:
        definition = self._definitions.get((capability_id, version))
        if definition is not None:
            return definition
        if any(registered_id == capability_id for registered_id, _ in self._definitions):
            raise CapabilityError(
                "CONTRACT_VERSION_UNSUPPORTED",
                "The requested capability contract version is not supported.",
            )
        raise CapabilityError("CAPABILITY_NOT_FOUND", "The requested capability is not available.")

    def definitions(self) -> tuple[CapabilityDefinition, ...]:
        return tuple(self._definitions.values())
