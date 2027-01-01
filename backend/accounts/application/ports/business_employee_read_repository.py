from typing import Protocol

from accounts.application.business_employee_read_model import BusinessEmployeeReadModel


class BusinessEmployeeReadRepository(Protocol):
    def list_active_business_employees(
        self, *, business_id: int, limit: int, offset: int
    ) -> tuple[BusinessEmployeeReadModel, ...]:
        ...
