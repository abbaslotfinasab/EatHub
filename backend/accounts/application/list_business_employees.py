from accounts.application.tenant_context import (
    BusinessAccessDeniedError,
    BusinessContextRequiredError,
    TenantContextResolver,
)
from core.enums import PermissionCode

MAX_PAGE_SIZE = 100


class BusinessEmployeesAccessDenied(Exception):
    """The authenticated member cannot view business employees."""


class ListBusinessEmployees:
    """List active members of a business after live tenant/RBAC resolution."""

    def __init__(self, *, tenant_context_resolver: TenantContextResolver, repository):
        self._tenant_context_resolver = tenant_context_resolver
        self._repository = repository

    def execute(
        self, *, actor_id: int, business_id: int, page: int = 1, page_size: int = 50
    ):
        if (
            type(page) is not int
            or page < 1
            or type(page_size) is not int
            or not 1 <= page_size <= MAX_PAGE_SIZE
        ):
            raise ValueError("Invalid business employee pagination.")

        try:
            tenant = self._tenant_context_resolver.resolve(
                user_id=actor_id,
                business_id=business_id,
            )
        except (BusinessAccessDeniedError, BusinessContextRequiredError) as exc:
            raise BusinessEmployeesAccessDenied() from exc

        if PermissionCode.EMPLOYEES_VIEW.value not in tenant.permissions:
            raise BusinessEmployeesAccessDenied()

        rows = self._repository.list_business_employees(
            business_id=tenant.business_id,
            limit=page_size + 1,
            offset=(page - 1) * page_size,
        )
        return rows[:page_size], len(rows) > page_size
