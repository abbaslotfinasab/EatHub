"""Isolated settings for the MCP OAuth provider compatibility spike.

This settings module is CI-only. It does not alter production settings or
register OAuth routes in the deployed application.
"""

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
    "ROTATE_REFRESH_TOKEN": True,
    "REFRESH_TOKEN_REUSE_PROTECTION": True,
    "ACCESS_TOKEN_EXPIRE_SECONDS": 900,
}
