from accounts.application.business_employee_read_model import BusinessEmployeeReadModel
from accounts.models import Membership


class DjangoBusinessEmployeeReadRepository:
    """Read-only tenant-scoped employee projection; never returns account contact data."""

    def list_active_business_employees(
        self, *, business_id: int, limit: int, offset: int
    ) -> tuple[BusinessEmployeeReadModel, ...]:
        if type(limit) is not int or limit < 1 or type(offset) is not int or offset < 0:
            raise ValueError("Employee pagination bounds are invalid.")
        rows = (
            Membership.objects.filter(
                business_id=business_id,
                is_active=True,
                business__is_active=True,
                user__is_active=True,
            )
            .order_by("user__name", "role__code", "pk")
            .values_list("pk", "user__name", "role__name", "role__code")[offset:offset + limit]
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
