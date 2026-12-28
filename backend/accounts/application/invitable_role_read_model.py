from dataclasses import dataclass


@dataclass(frozen=True)
class InvitableRoleReadModel:
    role_id: int
    name: str
    code: str
