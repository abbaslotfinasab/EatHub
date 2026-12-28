from accounts.application.invitable_role_read_model import InvitableRoleReadModel
from accounts.enums import RoleCode
from accounts.models import Role


class DjangoInvitableRoleReadRepository:
    """Read only roles assignable within the selected business."""

    def is_business_owner_role(self, *, role_id: int, business_id: int) -> bool:
        return Role.objects.filter(
            pk=role_id,
            business_id=business_id,
            code=RoleCode.OWNER,
        ).exists()

    def list_invitable_roles(self, *, business_id: int, limit: int, offset: int) -> tuple[InvitableRoleReadModel, ...]:
        if type(limit) is not int or limit < 1 or type(offset) is not int or offset < 0:
            raise ValueError("Role pagination bounds are invalid.")
        rows = (
            Role.objects.filter(business_id=business_id)
            .exclude(code=RoleCode.OWNER)
            .order_by("name", "code", "pk")
            .values_list("pk", "name", "code")[offset:offset + limit]
        )
        return tuple(InvitableRoleReadModel(role_id=pk, name=name, code=code) for pk, name, code in rows)
