from typing import Protocol

from accounts.application.invitable_role_read_model import InvitableRoleReadModel


class InvitableRoleReadRepository(Protocol):
    def is_business_owner_role(self, *, role_id: int, business_id: int) -> bool:
        ...

    def list_invitable_roles(
        self, *, business_id: int, limit: int, offset: int
    ) -> tuple[InvitableRoleReadModel, ...]:
        ...
