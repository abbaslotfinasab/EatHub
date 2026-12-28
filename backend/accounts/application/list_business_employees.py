from accounts.application.ports.business_employee_read_repository import BusinessEmployeeReadRepository
from accounts.application.tenant_context import (
    BusinessAccessDeniedError,
    BusinessContextRequiredError,
    TenantContextResolver,
)
from core.enums import PermissionCode

MAX_PAGE_SIZE = 100
MAX_PAGE = 100000


class BusinessEmployeesAccessDenied(Exception):
    """The authenticated member cannot view employees for this business."""


class ListBusinessEmployees:
    """List active employees for a business after resolving live tenant RBAC."""

    def __init__(
        self, *, tenant_context_resolver: TenantContextResolver,
        repository: BusinessEmployeeReadRepository,
    ):
        self._tenant_context_resolver = tenant_context_resolver
        self._repository = repository

    def execute(
        self, *, actor_id: int, business_id: int, page: int = 1, page_size: int = 50
    ):
        if type(page) is not int or not 1 <= page <= MAX_PAGE:
            raise ValueError("Invalid employee page.")
        if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("Invalid employee page size.")
        try:
            tenant = self._tenant_context_resolver.resolve(
                user_id=actor_id, business_id=business_id
            )
        except (BusinessAccessDeniedError, BusinessContextRequiredError) as exc:
            raise BusinessEmployeesAccessDenied() from exc
        if PermissionCode.EMPLOYEES_VIEW.value not in tenant.permissions:
            raise BusinessEmployeesAccessDenied()
        rows = self._repository.list_active_business_employees(
            business_id=tenant.business_id,
            limit=page_size + 1,
            offset=(page - 1) * page_size,
        )
        return rows[:page_size], len(rows) > page_size
