"""OAuth URLs used only by the isolated MCP OAuth compatibility tests.

The token endpoint is wrapped in one database transaction so registry client
row locks acquired during refresh validation remain held through DOT's complete
refresh rotation and access-token persistence.
"""

from django.db import transaction
from django.urls import include, path
from oauth2_provider.views import TokenView

urlpatterns = [
    path("o/token/", transaction.atomic(TokenView.as_view()), name="token"),
    path("o/", include("oauth2_provider.urls", namespace="oauth2_provider")),
]
