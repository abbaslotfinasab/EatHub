"""Composition root for Tax Policy application services."""

from tax_policy.application.draft_lifecycle import (
    CreateTaxPolicyDraft,
    ValidateTaxPolicyDraft,
)
from tax_policy.infrastructure.django.draft_repository import (
    DjangoTaxPolicyDraftRepository,
)


def create_tax_policy_draft() -> CreateTaxPolicyDraft:
    return CreateTaxPolicyDraft(DjangoTaxPolicyDraftRepository())


def validate_tax_policy_draft() -> ValidateTaxPolicyDraft:
    return ValidateTaxPolicyDraft(DjangoTaxPolicyDraftRepository())
