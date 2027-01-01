from typing import Protocol


class EmployeeDeactivationRepository(Protocol):
    def deactivate_employee(
        self, *, actor_id: int, business_id: int, membership_id: int,
        expected_current_role_id: int,
    ) -> int: ...
