from typing import Protocol


class EmployeeRoleUpdateRepository(Protocol):
    def update_employee_role(
        self, *, actor_id: int, business_id: int, membership_id: int, role_id: int
    ) -> None: ...
