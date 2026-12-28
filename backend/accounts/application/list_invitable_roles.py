from accounts.application.ports.invitable_role_read_repository import InvitableRoleReadRepository
from accounts.application.tenant_context import (
    BusinessAccessDeniedError,
    BusinessContextRequiredError,
    TenantContextResolver,
)
from accounts.enums import RoleCode
from core.enums import PermissionCode

MAX_PAGE_SIZE = 100
MAX_PAGE = 100000


class InvitableRolesAccessDenied(Exception):
    """The authenticated member cannot manage staff invitations."""


class ListInvitableRoles:
    """List roles assignable to new members of an authorized business."""

    def __init__(self, *, tenant_context_resolver: TenantContextResolver, repository: InvitableRoleReadRepository):
        self._tenant_context_resolver = tenant_context_resolver
        self._repository = repository

    def execute(self, *, actor_id: int, business_id: int, page: int = 1, page_size: int = 50):
        if type(page) is not int or not 1 <= page <= MAX_PAGE:
            raise ValueError("Invalid invitable role page.")
        if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("Invalid invitable role page size.")
        try:
            tenant = self._tenant_context_resolver.resolve(user_id=actor_id, business_id=business_id)
        except (BusinessAccessDeniedError, BusinessContextRequiredError) as exc:
            raise InvitableRolesAccessDenied() from exc
        if (
            tenant.role_code != RoleCode.OWNER
            or PermissionCode.EMPLOYEES_CREATE.value not in tenant.permissions
            or not self._repository.is_business_owner_role(
                role_id=tenant.role_id,
                business_id=tenant.business_id,
            )
        ):
            raise InvitableRolesAccessDenied()
        rows = self._repository.list_invitable_roles(
            business_id=tenant.business_id,
            limit=page_size + 1,
            offset=(page - 1) * page_size,
        )
        return rows[:page_size], len(rows) > page_size
