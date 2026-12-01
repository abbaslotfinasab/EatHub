from dataclasses import dataclass


@dataclass(frozen=True)
class BusinessProfileReadModel:
    business_id: int
    name: str
    slug: str
    logo_url: str | None
    number: str | None
    address: str
