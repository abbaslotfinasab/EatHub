"""Domain contract for a pending external-identity link challenge.

Only a one-way digest is represented here. The raw challenge is issued once by
the application boundary and must never be persisted or logged.
"""
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ExternalIdentityLinkChallenge:
    """A short-lived challenge bound to one user and one provider namespace."""

    challenge_digest: str = field(repr=False)
    user_id: int
    provider_namespace: str
    expires_at: datetime
    consumed_at: datetime | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.challenge_digest, str)
            or len(self.challenge_digest) != 64
            or any(char not in "0123456789abcdef" for char in self.challenge_digest)
        ):
            raise ValueError("Challenge digest must be a SHA-256 lowercase hex digest.")
        if isinstance(self.user_id, bool) or not isinstance(self.user_id, int) or self.user_id <= 0:
            raise ValueError("Challenge user ID must be a positive integer.")
        if (
            not isinstance(self.provider_namespace, str)
            or not self.provider_namespace
            or not self.provider_namespace.strip()
            or len(self.provider_namespace) > 128
        ):
            raise ValueError("A bounded provider namespace is required.")
        for value in (self.expires_at, self.consumed_at):
            if value is not None and (
                not isinstance(value, datetime)
                or value.tzinfo is None
                or value.utcoffset() is None
            ):
                raise ValueError("Challenge timestamps must be timezone-aware.")

    def __repr__(self) -> str:
        return (
            "ExternalIdentityLinkChallenge("
            "challenge_digest=<redacted>, "
            f"user_id={self.user_id}, "
            f"provider_namespace={self.provider_namespace!r}, "
            f"expires_at={self.expires_at!r}, "
            f"consumed_at={self.consumed_at!r})"
        )
