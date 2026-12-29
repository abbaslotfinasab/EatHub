from accounts.application.business_profile_read_model import BusinessProfileReadModel
from accounts.models import Business


class DjangoBusinessProfileReadRepository:
    def get_profile(self, *, business_id: int) -> BusinessProfileReadModel | None:
        business = Business.objects.filter(pk=business_id).first()
        if business is None:
            return None
        logo_url = business.logo.url if business.logo else None
        return BusinessProfileReadModel(
            id=business.pk,
            name=business.name,
            slug=business.slug,
            logo_url=logo_url,
            number=business.number,
            address=business.address,
            default_currency=business.default_currency,
        )
