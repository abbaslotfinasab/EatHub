from accounts.application.invitable_role_read_model import InvitableRoleReadModel
from accounts.enums import RoleCode
from accounts.models import Role


class DjangoInvitableRoleReadRepository:
    """Read only roles that may be assigned through the invitation lifecycle."""

    def list_invitable_roles(
        self, *, business_id: int, limit: int, offset: int
    ) -> tuple[InvitableRoleReadModel, ...]:
        rows = (
            Role.objects.filter(business_id=business_id)
            .exclude(code=RoleCode.OWNER)
            .order_by("name", "code", "pk")
            .values_list("pk", "name", "code")[offset : offset + limit]
        )
        return tuple(
            InvitableRoleReadModel(role_id=role_id, name=name, code=code)
            for role_id, name, code in rows
        )
