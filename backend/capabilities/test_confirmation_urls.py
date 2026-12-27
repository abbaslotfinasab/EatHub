"""Minimal URLConf for focused confirmation API tests."""
from django.urls import path

from capabilities.presentation.confirmation_api import (
    ConfirmationChallengeAPIView,
    ConfirmationCompletedResultAPIView,
)

urlpatterns = [
    path(
        "api/capability-confirmations/<str:locator>/result/",
        ConfirmationCompletedResultAPIView.as_view(),
        name="confirmation-completed-result",
    ),
    path(
        "api/capability-confirmations/<str:locator>/",
        ConfirmationChallengeAPIView.as_view(),
        name="confirmation-challenge",
    ),
]
