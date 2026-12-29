from django.db import transaction

from accounts.application.business_onboarding_result import CreatedBusiness
from accounts.enums import RoleCode
from accounts.infrastructure.django.rbac_initializer import DjangoRBACInitializer
from accounts.models import Business, Membership, Role, User


class DjangoBusinessOnboardingRepository:
    @transaction.atomic
    def create_business_with_owner(
        self, *, user_id: int, name: str, number: str, address: str, logo: str | None, default_currency: str | None = None
    ) -> CreatedBusiness:
        business = self._create_business_with_owner_model(
            user_id=user_id, name=name, number=number, address=address, logo=logo, default_currency=default_currency,
        )
        return CreatedBusiness(business_id=business.pk, business_name=business.name)

    @transaction.atomic
    def create_business_with_owner_model(
        self, *, user_id: int, name: str, number: str = "", address: str = "", logo: str | None = None, default_currency: str | None = None
    ) -> Business:
        """Compatibility adapter; omitted currency remains explicitly unconfigured."""
        return self._create_business_with_owner_model(
            user_id=user_id, name=name, number=number, address=address, logo=logo, default_currency=default_currency,
        )

    @staticmethod
    def _create_business_with_owner_model(*, user_id, name, number, address, logo, default_currency=None):
        user = User.objects.select_for_update().get(pk=user_id)
        business = Business.objects.create(
            name=name, number=number, address=address, logo=logo,
            default_currency=default_currency, inventory_enabled=False,
        )
        DjangoRBACInitializer.initialize(business)
        owner_role = Role.objects.get(business=business, code=RoleCode.OWNER)
        Membership.objects.create(user=user, business=business, role=owner_role, is_active=True)
        return business
