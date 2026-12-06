from typing import Protocol

from accounts.domain.external_identity import ExternalIdentityRecord
from accounts.domain.value_objects.external_identity_key import ExternalIdentityKey


class ExternalIdentityRepository(Protocol):
    """Read retained identity reservations without exposing ORM models.

    Implementations must include revoked rows in lookups: revocation disables
    authentication but does not release the provider key for another user.
    """

    def get_by_key(self, *, key: ExternalIdentityKey) -> ExternalIdentityRecord | None:
        ...
