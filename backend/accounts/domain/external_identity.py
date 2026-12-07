from dataclasses import dataclass, field
from enum import StrEnum

from accounts.domain.exceptions import InvalidExternalIdentityRecord
from accounts.domain.value_objects.external_identity_key import ExternalIdentityKey


class ExternalIdentityStatus(StrEnum):
    VERIFIED = "verified"
    REVOKED = "revoked"


@dataclass(frozen=True, slots=True)
class ExternalIdentityRecord:
    """Model-free view of a retained identity reservation."""

    key: ExternalIdentityKey = field(repr=False)
    user_id: int
    status: ExternalIdentityStatus

    def __post_init__(self) -> None:
        if isinstance(self.user_id, bool) or not isinstance(self.user_id, int) or self.user_id <= 0:
            raise InvalidExternalIdentityRecord("User ID must be a positive integer.")
        if not isinstance(self.key, ExternalIdentityKey):
            raise InvalidExternalIdentityRecord("A valid external identity key is required.")
        if not isinstance(self.status, ExternalIdentityStatus):
            raise InvalidExternalIdentityRecord("Status must be verified or revoked.")

    def __repr__(self) -> str:
        return f"ExternalIdentityRecord(user_id={self.user_id}, status={self.status.value!r}, key=<redacted>)"
