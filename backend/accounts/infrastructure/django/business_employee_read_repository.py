from accounts.application.business_employee_read_model import BusinessEmployeeReadModel
from accounts.models import Membership


class DjangoBusinessEmployeeReadRepository:
    """Read active members of one business as privacy-minimized DTOs."""

    def list_business_employees(
        self, *, business_id: int, limit: int, offset: int
    ) -> tuple[BusinessEmployeeReadModel, ...]:
        rows = (
            Membership.objects.filter(
                business_id=business_id,
                is_active=True,
                business__is_active=True,
                user__is_active=True,
            )
            .select_related("user", "role")
            .order_by("user__name", "role__code", "pk")
            .values_list("pk", "user__name", "role__name", "role__code")[
                offset : offset + limit
            ]
        )
        return tuple(
            BusinessEmployeeReadModel(
                membership_id=membership_id,
                display_name=display_name,
                role_name=role_name,
                role_code=role_code,
            )
            for membership_id, display_name, role_name, role_code in rows
        )
