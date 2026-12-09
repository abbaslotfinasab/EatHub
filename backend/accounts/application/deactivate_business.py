"""Application use case for irreversible business deactivation."""

from typing import Protocol


class BusinessLifecycleRepository(Protocol):
    def deactivate(self, *, business_id: int) -> bool: ...


class DeactivateBusiness:
    """Deactivate a business through its tenant-root lifecycle lock."""

    def __init__(self, repository: BusinessLifecycleRepository) -> None:
        self._repository = repository

    def execute(self, *, business_id: int) -> None:
        if not self._repository.deactivate(business_id=business_id):
            raise BusinessNotFoundError()


class BusinessNotFoundError(Exception):
    """The business does not exist or is already unavailable."""
