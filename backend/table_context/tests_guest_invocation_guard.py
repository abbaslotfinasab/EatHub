"""Guest dispatch must serialize with table-context lifecycle revocation."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import timedelta
from threading import Event
from unittest import skipUnless

from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from accounts.models import Business
from accounts.composition import deactivate_business
from table_context.infrastructure.guest_invocation_guard import (
    DjangoGuestTableSessionInvocationGuard,
    GuestTableSessionInvocationDenied,
)
from table_context.models import Table, TableQrCredential, TableSession
from table_context.services import (
    deactivate_table,
    revoke_qr_credential,
    revoke_table_session,
)
from capabilities.types import ActorContext, ActorType


def make_context(business_id, session_id):
    from capabilities.types import ActorContext, ActorType, ExecutionContext, TenantContext

    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.ANONYMOUS_CUSTOMER,
            actor_id=f"table-session:{session_id}",
            permissions=frozenset(),
        ),
        tenant=TenantContext(
            business_id=str(business_id),
            table_session_id=str(session_id),
        ),
        channel="mcp",
        disclosure_purpose="customer_restaurant_discovery",
        request_id="guest-dispatch-request",
        correlation_id="guest-dispatch-correlation",
    )


class GuestInvocationGuardTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Guest Guard Tenant")
        self.table = Table.objects.create(business=self.business, label="GUARD-01")
        self.qr = TableQrCredential.objects.create(
            table=self.table, token_digest="a" * 64, key_version="v1",
            issued_at=timezone.now(),
        )
        self.session = TableSession.objects.create(
            qr_credential=self.qr,
            session_token_digest="b" * 64,
            session_key_version="v1",
            token_issued_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=30),
        )
        self.guard = DjangoGuestTableSessionInvocationGuard()
        self.context = make_context(self.business.pk, self.session.pk)

    def test_runs_bounded_callback_with_active_context(self):
        result = self.guard.execute(
            context=self.context,
            operation=lambda: {"ok": True},
        )
        self.assertEqual(result, {"ok": True})

    def test_customer_actor_is_also_bound_to_active_table_session(self):
        from dataclasses import replace

        context = replace(
            self.context,
            actor=ActorContext(
                actor_type=ActorType.CUSTOMER,
                actor_id="customer:17",
                permissions=frozenset(),
            ),
        )
        self.assertEqual(
            self.guard.execute(context=context, operation=lambda: {"ok": True}),
            {"ok": True},
        )

    def test_non_customer_actor_is_rejected_before_callback(self):
        from dataclasses import replace

        context = replace(
            self.context,
            actor=ActorContext(
                actor_type=ActorType.RESTAURANT_MEMBER,
                actor_id="member:17",
                permissions=frozenset(),
            ),
        )
        called = []
        with self.assertRaises(GuestTableSessionInvocationDenied):
            self.guard.execute(context=context, operation=lambda: called.append(True))
        self.assertEqual(called, [])

    def test_revoked_session_is_rejected_before_callback(self):
        revoke_table_session(
            business_id=self.business.pk,
            table_session_id=self.session.pk,
        )
        called = []
        with self.assertRaises(GuestTableSessionInvocationDenied):
            self.guard.execute(
                context=self.context,
                operation=lambda: called.append(True),
            )
        self.assertEqual(called, [])

    def test_mismatched_business_is_rejected_before_callback(self):
        other = Business.objects.create(name="Other Guest Guard Tenant")
        context = make_context(other.pk, self.session.pk)
        called = []
        with self.assertRaises(GuestTableSessionInvocationDenied):
            self.guard.execute(context=context, operation=lambda: called.append(True))
        self.assertEqual(called, [])

    def test_noncanonical_guest_context_ids_are_rejected_before_callback(self):
        from dataclasses import replace
        from capabilities.types import TenantContext

        for value in ("0", "00", "042", "-1", "+1", "１２", "9223372036854775808"):
            with self.subTest(value=value):
                context = replace(
                    self.context,
                    tenant=TenantContext(
                        business_id=value,
                        table_session_id=str(self.session.pk),
                    ),
                )
                called = []
                with self.assertRaises(GuestTableSessionInvocationDenied):
                    self.guard.execute(context=context, operation=lambda: called.append(True))
                self.assertEqual(called, [])


@skipUnless(connection.vendor == "postgresql", "PostgreSQL row-lock semantics are required.")
class GuestInvocationGuardRaceTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.business = Business.objects.create(name="Guest Guard Race Tenant")
        self.table = Table.objects.create(business=self.business, label="GUARD-RACE-01")
        self.qr = TableQrCredential.objects.create(
            table=self.table, token_digest="c" * 64, key_version="v1",
            issued_at=timezone.now(),
        )
        self.session = TableSession.objects.create(
            qr_credential=self.qr,
            session_token_digest="d" * 64,
            session_key_version="v1",
            token_issued_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=30),
        )
        self.context = make_context(self.business.pk, self.session.pk)

    def test_dispatch_holds_lifecycle_locks_until_handler_returns(self):
        handler_entered = Event()
        release_handler = Event()

        def dispatch():
            close_old_connections()
            try:
                return DjangoGuestTableSessionInvocationGuard().execute(
                    context=self.context,
                    operation=lambda: (
                        handler_entered.set(),
                        release_handler.wait(timeout=10),
                        "completed",
                    )[-1],
                )
            finally:
                close_old_connections()

        def revoke():
            close_old_connections()
            try:
                revoke_table_session(
                    business_id=self.business.pk,
                    table_session_id=self.session.pk,
                )
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            dispatch_future = pool.submit(dispatch)
            self.assertTrue(handler_entered.wait(timeout=5))
            revoke_future = pool.submit(revoke)
            try:
                with self.assertRaises(FutureTimeoutError):
                    revoke_future.result(timeout=0.2)
            finally:
                release_handler.set()
            self.assertEqual(dispatch_future.result(timeout=10), "completed")
            revoke_future.result(timeout=10)

        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.revoked_at)

    def test_revocation_winning_before_dispatch_prevents_handler(self):
        revoke_table_session(
            business_id=self.business.pk,
            table_session_id=self.session.pk,
        )
        called = []
        with self.assertRaises(GuestTableSessionInvocationDenied):
            DjangoGuestTableSessionInvocationGuard().execute(
                context=self.context,
                operation=lambda: called.append(True),
            )
        self.assertEqual(called, [])


    def _assert_lifecycle_writer_waits_for_guest_handler(self, mutate):
        handler_entered = Event()
        release_handler = Event()

        def dispatch():
            close_old_connections()
            try:
                return DjangoGuestTableSessionInvocationGuard().execute(
                    context=self.context,
                    operation=lambda: (
                        handler_entered.set(),
                        release_handler.wait(timeout=10),
                        "completed",
                    )[-1],
                )
            finally:
                close_old_connections()

        def lifecycle_write():
            close_old_connections()
            try:
                mutate()
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            dispatch_future = pool.submit(dispatch)
            self.assertTrue(handler_entered.wait(timeout=5))
            mutation_future = pool.submit(lifecycle_write)
            try:
                with self.assertRaises(FutureTimeoutError):
                    mutation_future.result(timeout=0.2)
            finally:
                release_handler.set()
            self.assertEqual(dispatch_future.result(timeout=10), "completed")
            mutation_future.result(timeout=10)

    def test_qr_revocation_waits_for_inflight_guest_handler(self):
        self._assert_lifecycle_writer_waits_for_guest_handler(
            lambda: revoke_qr_credential(
                business_id=self.business.pk,
                credential_id=self.qr.pk,
            )
        )
        self.qr.refresh_from_db()
        self.assertIsNotNone(self.qr.revoked_at)

    def test_table_deactivation_waits_for_inflight_guest_handler(self):
        from table_context.services import deactivate_table

        self._assert_lifecycle_writer_waits_for_guest_handler(
            lambda: deactivate_table(
                business_id=self.business.pk,
                table_id=self.table.pk,
            )
        )
        self.table.refresh_from_db()
        self.assertFalse(self.table.is_active)

    def test_business_deactivation_waits_for_inflight_guest_handler(self):
        self._assert_lifecycle_writer_waits_for_guest_handler(
            lambda: deactivate_business().execute(business_id=self.business.pk)
        )
        self.business.refresh_from_db()
        self.assertFalse(self.business.is_active)
