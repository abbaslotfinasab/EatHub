"""Isolated settings for the MCP OAuth provider compatibility spike.

This settings module is CI-only. It does not alter production settings or
register OAuth routes in the deployed application.
"""

from .settings import *  # noqa: F403

INSTALLED_APPS = [*INSTALLED_APPS, "oauth2_provider", "mcp_oauth_server"]  # noqa: F405
ROOT_URLCONF = "EatHub.urls_mcp_oauth_spike"
ALLOWED_HOSTS = [*ALLOWED_HOSTS, "testserver"]  # noqa: F405

OAUTH2_PROVIDER = {
    # Member write grants are capability-specific and remain separately
    # constrained by each registered OAuth client's allowed_scopes policy.
    # Guest menu access is minted by the separate TableSession-bound issuer.
    "SCOPES": {
        "eathub:mcp:read": "Read public EatHub restaurant and menu information.",
        "business:create": "Create a business owned by the authenticated account.",
        "business:profile:update": "Update the authenticated tenant's business profile.",
        "employees:role:update": "Change employee roles in the authenticated business after confirmation.",
        "employees:deactivate": "Deactivate an employee membership after explicit confirmation.",
    },
    "SCOPES_BACKEND_CLASS": "mcp_oauth_spike.scopes.EatHubClientScopes",
    "ALLOWED_REDIRECT_URI_SCHEMES": ["https"],
    "ALLOW_URI_WILDCARDS": False,
    "PKCE_REQUIRED": True,
    "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
    "COMPLIANT_BCP_RFC9700_PKCE_REQUIRED": True,
    "ROTATE_REFRESH_TOKEN": True,
    "REFRESH_TOKEN_REUSE_PROTECTION": True,
    "COMPLIANT_BCP_RFC9700_REFRESH_TOKEN": True,
    # Hashed-at-rest tokens cannot support a non-zero refresh retry grace period.
    "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE": True,
    "REFRESH_TOKEN_GRACE_PERIOD_SECONDS": 0,
    "ACCESS_TOKEN_EXPIRE_SECONDS": 900,
}

# Signing material is supplied only by the isolated test/runtime environment.
# No private key or production issuer is committed to the repository.
MCP_OAUTH_JWT_ISSUER = os.environ.get("MCP_OAUTH_JWT_ISSUER", "")
MCP_OAUTH_JWT_RESOURCE_AUDIENCE = os.environ.get("MCP_OAUTH_JWT_RESOURCE_AUDIENCE", "")
MCP_OAUTH_JWT_PRIVATE_KEY = os.environ.get("MCP_OAUTH_JWT_PRIVATE_KEY", "")
MCP_OAUTH_JWT_KEY_ID = os.environ.get("MCP_OAUTH_JWT_KEY_ID", "")
MCP_OAUTH_JWT_ALGORITHM = "RS256"

# Legacy settings-only client authorization is disabled unless an isolated test opts in.
MCP_OAUTH_ALLOW_LEGACY_SETTINGS_CLIENTS = False

# Empty by default: no OAuth client may request scopes until explicitly
# provisioned by trusted server-side configuration.
MCP_OAUTH_CLIENT_SCOPE_POLICY = {}
# Only explicitly enabled clients may authorize, refresh, or pass runtime activity checks.
MCP_OAUTH_CLIENT_ENABLED = {}

OAUTH2_PROVIDER["OAUTH2_VALIDATOR_CLASS"] = (
    "mcp_oauth_spike.jwt_issuer.EatHubMemberJWTValidator"
)
