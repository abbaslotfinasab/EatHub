from accounts.application.business_profile_read_model import BusinessProfileReadModel
from accounts.application.ports.business_profile_read_repository import BusinessProfileReadRepository


class BusinessProfileNotFoundError(Exception):
    """Raised when the selected business no longer exists."""


class GetBusinessProfile:
    def __init__(self, repository: BusinessProfileReadRepository) -> None:
        self._repository = repository

    def execute(self, *, business_id: int) -> BusinessProfileReadModel:
        profile = self._repository.get_profile(business_id=business_id)
        if profile is None:
            raise BusinessProfileNotFoundError()
        return profile
