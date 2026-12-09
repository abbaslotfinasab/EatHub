"""Django factory for the guest TableSession invocation guard."""
from table_context.infrastructure.guest_invocation_guard import (
    DjangoGuestTableSessionInvocationGuard,
)


def build_guest_table_session_invocation_guard() -> DjangoGuestTableSessionInvocationGuard:
    return DjangoGuestTableSessionInvocationGuard()
