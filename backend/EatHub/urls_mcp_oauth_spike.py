"""OAuth URLs used only by the isolated MCP OAuth compatibility tests."""

from django.urls import include, path

urlpatterns = [
    path("o/", include("oauth2_provider.urls", namespace="oauth2_provider")),
]
