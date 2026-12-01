from typing import Protocol

from accounts.application.business_profile_read_model import BusinessProfileReadModel


class BusinessProfileReadRepository(Protocol):
    def get_profile(self, *, business_id: int) -> BusinessProfileReadModel | None:
        ...
