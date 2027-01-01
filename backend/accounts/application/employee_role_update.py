from accounts.application.ports.employee_role_update_repository import EmployeeRoleUpdateRepository


class EmployeeRoleUpdateDenied(Exception):
    """The actor cannot change this employee's role in the selected business."""


class EmployeeRoleUpdateUnavailable(Exception):
    """The selected employee, role, or business is unavailable."""


class UpdateEmployeeRole:
    def __init__(self, repository: EmployeeRoleUpdateRepository):
        self._repository = repository

    def execute(self, *, actor_id: int, business_id: int, membership_id: int, role_id: int) -> None:
        for value in (actor_id, business_id, membership_id, role_id):
            if type(value) is not int or value < 1:
                raise EmployeeRoleUpdateUnavailable()
        self._repository.update_employee_role(
            actor_id=actor_id, business_id=business_id,
            membership_id=membership_id, role_id=role_id,
        )
