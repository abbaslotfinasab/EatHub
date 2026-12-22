from dataclasses import dataclass


@dataclass(frozen=True)
class BusinessProfileReadModel:
    id: int
    name: str
    slug: str
    logo_url: str | None
    number: str | None
    address: str
    currency_code: str = ""
