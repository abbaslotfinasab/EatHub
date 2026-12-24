from django.urls import path

from capabilities.presentation.confirmation_api import (
    ConfirmationChallengeAPIView,
    ConfirmationCompletedResultAPIView,
)

app_name = "capability-confirmations"

urlpatterns = [
    path(
        "<str:locator>/result/",
        ConfirmationCompletedResultAPIView.as_view(),
        name="confirmation-completed-result",
    ),
    path(
        "<str:locator>/",
        ConfirmationChallengeAPIView.as_view(),
        name="confirmation-challenge",
    ),
]
