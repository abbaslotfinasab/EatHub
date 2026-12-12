"""Explicit token-validator composition for the MCP runtime.

This factory wires fixed issuer routing through the mandatory member-token
revocation gate. It does not mount ASGI routes or construct provider credentials.
"""
from __future__ import annotations

from collections.abc import Mapping

from mcp_runtime.issuer_router import IssuerRoutingAccessTokenValidator
from mcp_runtime.revocation import (
    DotCompatibleActivityChecker,
    DotActivityCheckerAdapter,
    MemberRevocationAwareValidator,
)
from mcp_runtime.token_contract import OAuthAccessTokenValidator


def build_access_token_validator(
    *,
    validators_by_issuer: Mapping[str, OAuthAccessTokenValidator],
    member_issuer: str,
    guest_issuers: frozenset[str],
    dot_activity_checker: DotCompatibleActivityChecker,
) -> MemberRevocationAwareValidator:
    """Build the only supported runtime chain for member and guest issuers.

    All issuers are selected from the fixed local map. Member tokens then pass
    the mandatory DOT online activity check; guest issuers retain their own
    separate TableSession lifecycle.
    """
    if dot_activity_checker is None:
        raise ValueError("A mandatory DOT activity checker is required.")

    router = IssuerRoutingAccessTokenValidator(
        validators_by_issuer=validators_by_issuer,
    )
    if member_issuer not in router.trusted_issuers:
        raise ValueError("The configured member issuer must have a trusted validator.")
    if not isinstance(guest_issuers, frozenset):
        raise ValueError("Guest issuers must be supplied as an explicit frozenset.")
    expected_guest_issuers = router.trusted_issuers - {member_issuer}
    if guest_issuers != expected_guest_issuers:
        raise ValueError("Every trusted non-member issuer must be explicitly classified as a guest issuer.")

    return MemberRevocationAwareValidator(
        delegate=router,
        member_issuer=member_issuer,
        guest_issuers=guest_issuers,
        activity_checker=DotActivityCheckerAdapter(checker=dot_activity_checker),
    )
