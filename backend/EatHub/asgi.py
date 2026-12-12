"""
ASGI config for EatHub project.

The MCP endpoint is opt-in and remains unavailable until a production
composition factory is explicitly installed. Default startup is Django-only.
"""
import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "EatHub.settings")

django_application = get_asgi_application()

from mcp_runtime.asgi import build_feature_gated_asgi
from mcp_runtime.config import load_mcp_runtime_config

# No OAuth/MCP signing material is read in disabled mode. If an operator
# explicitly enables MCP before its reviewed production factory is installed,
# startup fails closed rather than mounting the local SDK probe or an
# unauthenticated transport.
application = build_feature_gated_asgi(
    django_app=django_application,
    runtime_config=load_mcp_runtime_config(),
)
