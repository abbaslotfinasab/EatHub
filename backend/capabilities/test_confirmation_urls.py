"""Test-only URL configuration for the authenticated confirmation API."""

from django.urls import include, path

urlpatterns = [
    path(
        "api/capability-confirmations/",
        include("capabilities.presentation.confirmation_urls"),
    ),
]
