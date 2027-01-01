"""Backward-compatible import for OAuth Toolkit spike tests.

Production implementation lives in mcp_oauth_server.member_oauth.
"""
from mcp_oauth_server.member_oauth import (
    MEMBER_ALLOWED_SCOPES,
    EatHubMemberJWTValidator,
    _https_uri,
    _single_resource_audience,
    issue_member_access_token,
    published_member_jwks,
)

__all__ = [
    "MEMBER_ALLOWED_SCOPES",
    "EatHubMemberJWTValidator",
    "issue_member_access_token",
    "published_member_jwks",
]
