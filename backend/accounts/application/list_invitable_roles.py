from accounts.application.ports.invitable_role_read_repository import (
    InvitableRoleReadRepository,
)
from accounts.application.tenant_context import (
    BusinessAccessDeniedError,
    BusinessContextRequiredError,
    TenantContextResolver,
)
from accounts.enums import RoleCode
from core.enums import PermissionCode


class InvitableRolesAccessDenied(Exception):
    """The authenticated member cannot manage staff invitations."""


class ListInvitableRoles:
    """List roles assignable to new members of an authorized business."""

    def __init__(
        self,
        *,
        tenant_context_resolver: TenantContextResolver,
        repository: InvitableRoleReadRepository,
    ) -> None:
        self._tenant_context_resolver = tenant_context_resolver
        self._repository = repository

    def execute(
        self, *, actor_id: int, business_id: int
    ):
        try:
            tenant = self._tenant_context_resolver.resolve(
                user_id=actor_id,
                business_id=business_id,
            )
        except (BusinessAccessDeniedError, BusinessContextRequiredError) as exc:
            raise InvitableRolesAccessDenied() from exc
        if (
            tenant.role_code != RoleCode.OWNER
            or PermissionCode.EMPLOYEES_CREATE.value not in tenant.permissions
        ):
            raise InvitableRolesAccessDenied()
        return self._repository.list_invitable_roles(business_id=tenant.business_id)
