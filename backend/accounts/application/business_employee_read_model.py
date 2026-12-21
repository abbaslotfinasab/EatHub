from dataclasses import dataclass


@dataclass(frozen=True)
class BusinessEmployeeReadModel:
    membership_id: int
    display_name: str
    role_name: str
    role_code: str
