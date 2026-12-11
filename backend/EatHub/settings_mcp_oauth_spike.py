"""Isolated settings for the MCP OAuth provider integration spike.

CI/test-only: this module never changes production settings or URL mounts.
"""
import os

from .settings import *  # noqa: F403

INSTALLED_APPS = [*INSTALLED_APPS, "oauth2_provider"]  # noqa: F405
ROOT_URLCONF = "EatHub.urls_mcp_oauth_spike"
ALLOWED_HOSTS = [*ALLOWED_HOSTS, "testserver"]  # noqa: F405

OAUTH2_PROVIDER = {
    "SCOPES": {
        "eathub:mcp:read": "Read public EatHub restaurant and menu information.",
        "eathub:mcp:write": "Perform explicitly authorized EatHub operations.",
    },
    "DEFAULT_SCOPES": [],
    "PKCE_REQUIRED": True,
    "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
    "COMPLIANT_BCP_RFC9700_PKCE_REQUIRED": True,
    "ROTATE_REFRESH_TOKEN": True,
    "REFRESH_TOKEN_REUSE_PROTECTION": True,
    "COMPLIANT_BCP_RFC9700_REFRESH_TOKEN": True,
    "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE": True,
    "REFRESH_TOKEN_GRACE_PERIOD_SECONDS": 0,
    "ACCESS_TOKEN_EXPIRE_SECONDS": 900,
}

# Test/runtime-only signing material; no key material is committed.
MCP_OAUTH_JWT_ISSUER = os.environ.get("MCP_OAUTH_JWT_ISSUER", "")
MCP_OAUTH_JWT_PRIVATE_KEY = os.environ.get("MCP_OAUTH_JWT_PRIVATE_KEY", "")
MCP_OAUTH_JWT_KEY_ID = os.environ.get("MCP_OAUTH_JWT_KEY_ID", "")
MCP_OAUTH_JWT_ALGORITHM = "RS256"

OAUTH2_PROVIDER["OAUTH2_VALIDATOR_CLASS"] = (
    "mcp_oauth_spike.jwt_issuer.EatHubMemberJWTValidator"
)
