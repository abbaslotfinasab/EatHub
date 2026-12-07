from dataclasses import dataclass, field

from accounts.domain.exceptions import InvalidExternalIdentityKey


@dataclass(frozen=True, slots=True)
class ExternalIdentityKey:
    """Opaque provider key; values are validated but never normalized.

    Provider namespace, issuer and subject are case-sensitive opaque identifiers.
    Their exact values must be preserved for equality and database uniqueness.
    """

    provider_namespace: str = field(repr=False)
    issuer: str = field(repr=False)
    subject: str = field(repr=False)

    def __post_init__(self) -> None:
        for name, value in (
            ("Provider namespace", self.provider_namespace),
            ("Issuer", self.issuer),
            ("Subject", self.subject),
        ):
            if not isinstance(value, str) or not value or not value.strip():
                raise InvalidExternalIdentityKey(f"{name} must be a non-empty string.")

    def __repr__(self) -> str:
        # These identifiers are pseudonymous personal data; keep them out of logs.
        return "ExternalIdentityKey(<redacted>)"
