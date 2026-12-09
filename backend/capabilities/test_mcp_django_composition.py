"""The Django dispatcher composition must always wire the guest lifecycle guard."""
from django.test import SimpleTestCase

from capabilities.django_composition import build_django_capability_dispatcher
from capabilities.registry import CapabilityRegistry
from table_context.infrastructure.guest_invocation_guard import (
    DjangoGuestTableSessionInvocationGuard,
)


class RateLimiter:
    def check(self, **_kwargs):
        return None


class DjangoCapabilityCompositionTests(SimpleTestCase):
    def test_composition_wires_lifecycle_guard_and_durable_adapters(self):
        dispatcher = build_django_capability_dispatcher(
            registry=CapabilityRegistry(),
            rate_limiter=RateLimiter(),
        )

        self.assertIsInstance(
            dispatcher._guest_invocation_guard,
            DjangoGuestTableSessionInvocationGuard,
        )
        self.assertIsNotNone(dispatcher._audit_sink)
        self.assertIsNotNone(dispatcher._idempotency_store)
        self.assertIsNotNone(dispatcher._rate_limiter)
