"""Immutable, server-owned trust-domain descriptors for MCP capabilities.

A descriptor is selected only by the canonical capability ID/version already
resolved from the server publication allow-list. Request arguments and MCP
metadata cannot select or override a trust domain.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Iterable, Mapping

from capabilities.registry import CapabilityDefinition
from capabilities.types import ActorType, TenantMode


@dataclass(frozen=True, slots=True)
class CapabilityTrustDomain:
    capability_id: str
    version: str
    disclosure_purpose: str
    allowed_actor_types: frozenset[ActorType]
    tenant_mode: TenantMode

    def __post_init__(self) -> None:
        if not isinstance(self.capability_id, str) or not self.capability_id.strip():
            raise ValueError("A canonical capability ID is required.")
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("A capability contract version is required.")
        if not isinstance(self.disclosure_purpose, str) or not self.disclosure_purpose.strip():
            raise ValueError("A server-configured disclosure purpose is required.")
        if not isinstance(self.allowed_actor_types, frozenset) or not self.allowed_actor_types:
            raise ValueError("At least one trusted principal mode is required.")
        if any(not isinstance(value, ActorType) for value in self.allowed_actor_types):
            raise ValueError("Trust-domain principal modes must be recognized actor types.")
        if not isinstance(self.tenant_mode, TenantMode):
            raise ValueError("A recognized tenant mode is required.")

    @classmethod
    def from_definition(
        cls,
        definition: CapabilityDefinition,
        *,
        disclosure_purpose: str,
    ) -> "CapabilityTrustDomain":
        """Bind trust routing to the canonical capability contract."""
        return cls(
            capability_id=definition.capability_id,
            version=definition.version,
            disclosure_purpose=disclosure_purpose,
            allowed_actor_types=definition.allowed_actor_types,
            tenant_mode=definition.tenant_mode,
        )


class CapabilityTrustDomainRegistry:
    """Read-only exact-version map; no wildcard or fallback resolution."""

    def __init__(self, descriptors: Iterable[CapabilityTrustDomain]) -> None:
        values: dict[tuple[str, str], CapabilityTrustDomain] = {}
        for descriptor in descriptors:
            if not isinstance(descriptor, CapabilityTrustDomain):
                raise ValueError("Only validated capability trust-domain descriptors may be registered.")
            key = (descriptor.capability_id, descriptor.version)
            if key in values:
                raise ValueError("Duplicate capability trust-domain descriptor.")
            values[key] = descriptor
        if not values:
            raise ValueError("At least one capability trust-domain descriptor is required.")
        self._descriptors: Mapping[tuple[str, str], CapabilityTrustDomain] = MappingProxyType(values)

    def resolve(self, capability_id: str, version: str) -> CapabilityTrustDomain:
        descriptor = self._descriptors.get((capability_id, version))
        if descriptor is None:
            raise PermissionError("No trusted context is configured for this capability contract.")
        return descriptor

    def validate_definition(self, definition: CapabilityDefinition) -> None:
        descriptor = self.resolve(definition.capability_id, definition.version)
        if (
            descriptor.allowed_actor_types != definition.allowed_actor_types
            or descriptor.tenant_mode != definition.tenant_mode
            or descriptor.disclosure_purpose not in definition.allowed_disclosure_purposes
        ):
            raise ValueError("Capability trust-domain descriptor conflicts with its canonical contract.")

    def keys(self) -> frozenset[tuple[str, str]]:
        return frozenset(self._descriptors)
