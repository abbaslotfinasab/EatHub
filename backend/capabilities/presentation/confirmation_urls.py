from django.urls import path

from capabilities.presentation.confirmation_api import ConfirmationChallengeAPIView

app_name = "capability-confirmations"

urlpatterns = [
    path(
        "<str:locator>/",
        ConfirmationChallengeAPIView.as_view(),
        name="confirmation-challenge",
    ),
]
