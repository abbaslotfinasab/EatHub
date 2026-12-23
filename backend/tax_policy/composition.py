"""Composition root for Tax Policy application services."""

from tax_policy.application.draft_lifecycle import (
    CreateTaxPolicyDraft,
    ValidateTaxPolicyDraft,
)
from tax_policy.application.draft_update import UpdateTaxPolicyDraft
from tax_policy.application.resolution import ResolvePublishedTaxPolicy
from tax_policy.infrastructure.django.draft_repository import (
    DjangoTaxPolicyDraftRepository,
)
from tax_policy.infrastructure.django.draft_update_repository import (
    DjangoTaxPolicyDraftUpdateRepository,
)
from tax_policy.infrastructure.django.resolution_repository import (
    DjangoTaxPolicyResolutionRepository,
)


def create_tax_policy_draft() -> CreateTaxPolicyDraft:
    return CreateTaxPolicyDraft(DjangoTaxPolicyDraftRepository())


def validate_tax_policy_draft() -> ValidateTaxPolicyDraft:
    return ValidateTaxPolicyDraft(DjangoTaxPolicyDraftRepository())


def update_tax_policy_draft() -> UpdateTaxPolicyDraft:
    return UpdateTaxPolicyDraft(DjangoTaxPolicyDraftUpdateRepository())


def resolve_published_tax_policy() -> ResolvePublishedTaxPolicy:
    return ResolvePublishedTaxPolicy(DjangoTaxPolicyResolutionRepository())

from tax_policy.application.publication import (
    ExecuteTaxPolicyConfirmation,
    PrepareTaxPolicyConfirmation,
)
from tax_policy.infrastructure.django.publication_repository import (
    DjangoTaxPolicyPublicationRepository,
)


def prepare_tax_policy_confirmation() -> PrepareTaxPolicyConfirmation:
    return PrepareTaxPolicyConfirmation(DjangoTaxPolicyPublicationRepository())


def execute_tax_policy_confirmation() -> ExecuteTaxPolicyConfirmation:
    return ExecuteTaxPolicyConfirmation(DjangoTaxPolicyPublicationRepository())
