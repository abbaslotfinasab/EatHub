from accounts.application.ports.employee_deactivation_repository import EmployeeDeactivationRepository


class EmployeeDeactivationDenied(Exception):
    """The actor is not the authorized business Owner or targets themselves."""


class EmployeeDeactivationUnavailable(Exception):
    """The selected business or employee membership is unavailable."""


class EmployeeDeactivationConflict(Exception):
    """The employee or business-owner state changed after confirmation."""


class DeactivateEmployee:
    """Canonical application use case for one confirmed membership deactivation."""

    def __init__(self, repository: EmployeeDeactivationRepository):
        self._repository = repository

    def execute(
        self, *, actor_id: int, business_id: int, membership_id: int,
        expected_current_role_id: int,
    ) -> int:
        for value in (actor_id, business_id, membership_id, expected_current_role_id):
            if type(value) is not int or value < 1:
                raise EmployeeDeactivationUnavailable()
        return self._repository.deactivate_employee(
            actor_id=actor_id, business_id=business_id, membership_id=membership_id,
            expected_current_role_id=expected_current_role_id,
        )
