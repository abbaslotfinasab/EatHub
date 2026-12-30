from concurrent.futures import ThreadPoolExecutor
import base64
import hashlib
from datetime import timedelta
from threading import Barrier, Event
from unittest import skipUnless

from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import Business
from accounts.composition import deactivate_business
from table_context.models import Table, TableHandoffCode, TableQrCredential, TableSession
from mcp_runtime.guest_issuance import GUEST_MENU_SCOPE, build_guest_access_token_claims
from mcp_sdk_spike.table_session_lookup import DjangoTableSessionLookup
from table_context.services import (
    TableContextInvalid,
    consume_handoff_code,
    bind_handoff_for_guest_oauth,
    consume_handoff_for_oauth,
    deactivate_table,
    issue_qr_credential,
    resolve_qr_token,
    resolve_session_credential,
    revoke_qr_credential,
    revoke_table_session,
)


@override_settings(
    TABLE_CONTEXT_HMAC_KEYS={"v1": "k" * 32},
    TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION="v1",
)
class TableContextLifecycleTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Table Context Test")
        self.table = Table.objects.create(business=self.business, label="T-01")

    def test_qr_and_session_secrets_are_stored_only_as_digests(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        credential = TableQrCredential.objects.get(pk=issued.credential_id)
        self.assertNotEqual(credential.token_digest, issued.raw_token)
        self.assertEqual(len(credential.token_digest), 64)

        resolved = resolve_qr_token(issued.raw_token)
        session = TableSession.objects.get(pk=resolved.table_session_id)
        handoff = TableHandoffCode.objects.get(table_session=session)

        self.assertIsNone(session.session_token_digest)
        self.assertNotEqual(handoff.code_digest, resolved.handoff_code)
        self.assertEqual(len(handoff.code_digest), 64)

        trusted = consume_handoff_code(resolved.handoff_code)
        session.refresh_from_db()
        self.assertNotEqual(session.session_token_digest, trusted.bearer_credential)
        self.assertEqual(len(session.session_token_digest), 64)

        context = resolve_session_credential(trusted.bearer_credential)
        self.assertEqual(context["business_id"], self.business.pk)
        self.assertEqual(context["table_id"], self.table.pk)
        self.assertEqual(context["table_session_id"], session.pk)

    def test_each_scan_creates_an_independent_session(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        first = resolve_qr_token(issued.raw_token)
        second = resolve_qr_token(issued.raw_token)
        self.assertNotEqual(first.table_session_id, second.table_session_id)

    def test_handoff_can_be_consumed_only_once(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        resolved = resolve_qr_token(issued.raw_token)
        consume_handoff_code(resolved.handoff_code)
        with self.assertRaises(TableContextInvalid):
            consume_handoff_code(resolved.handoff_code)

    def test_guest_token_claims_are_derived_from_consumed_oauth_handoff(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        resolved = resolve_qr_token(issued.raw_token)

        verifier = "v" * 43
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        client_id = "chatgpt-guest-client"
        redirect_uri = "https://chatgpt.com/aip/eathub/callback"
        bind_handoff_for_guest_oauth(
            resolved.handoff_code, client_id=client_id,
            redirect_uri=redirect_uri, code_challenge=challenge,
        )
        binding = consume_handoff_for_oauth(
            resolved.handoff_code, client_id=client_id,
            redirect_uri=redirect_uri, code_verifier=verifier,
        )
        issued_at = timezone.now()
        claims = build_guest_access_token_claims(
            binding,
            issuer="https://guest-auth.example.test",
            audience="https://mcp.example.test",
            client_id="chatgpt-guest-client",
            now=issued_at,
        )

        self.assertEqual(claims.table_session_id, str(resolved.table_session_id))
        self.assertEqual(claims.subject, f"guest-table-session:{resolved.table_session_id}")
        self.assertEqual(
            claims.expires_at,
            min(resolved.session_expires_at, issued_at + timedelta(seconds=900)),
        )
        self.assertEqual(claims.scopes, frozenset({GUEST_MENU_SCOPE}))
        self.assertFalse(hasattr(claims, "business_id"))
        self.assertFalse(hasattr(claims, "table_id"))
        self.assertFalse(hasattr(claims, "bearer_credential"))

        # The same one-time handoff cannot be consumed to mint a second claim set.
        with self.assertRaises(TableContextInvalid):
            second_binding = consume_handoff_for_oauth(
                resolved.handoff_code, client_id=client_id,
                redirect_uri=redirect_uri, code_verifier=verifier,
            )
            build_guest_access_token_claims(
                second_binding,
                issuer="https://guest-auth.example.test",
                audience="https://mcp.example.test",
                client_id="chatgpt-guest-client",
                now=timezone.now(),
            )

    def test_oauth_handoff_returns_only_minimal_signed_session_binding(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        resolved = resolve_qr_token(issued.raw_token)

        verifier = "v" * 43
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        client_id = "chatgpt-guest-client"
        redirect_uri = "https://chatgpt.com/aip/eathub/callback"
        bind_handoff_for_guest_oauth(
            resolved.handoff_code, client_id=client_id,
            redirect_uri=redirect_uri, code_challenge=challenge,
        )
        binding = consume_handoff_for_oauth(
            resolved.handoff_code, client_id=client_id,
            redirect_uri=redirect_uri, code_verifier=verifier,
        )

        self.assertEqual(binding.table_session_id, resolved.table_session_id)
        self.assertEqual(binding.expires_at, resolved.session_expires_at)
        self.assertFalse(hasattr(binding, "bearer_credential"))
        self.assertFalse(hasattr(binding, "business_id"))
        self.assertFalse(hasattr(binding, "table_id"))

        session = TableSession.objects.get(pk=resolved.table_session_id)
        self.assertIsNotNone(session.session_token_digest)
        self.assertEqual(len(session.session_token_digest), 64)
        with self.assertRaises(TableContextInvalid):
            consume_handoff_for_oauth(
                resolved.handoff_code, client_id=client_id,
                redirect_uri=redirect_uri, code_verifier=verifier,
            )

    def test_qr_rotation_revokes_the_previous_credential(self):
        first = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        second = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        self.assertEqual(
            TableQrCredential.objects.filter(table=self.table, revoked_at__isnull=True).count(),
            1,
        )
        with self.assertRaises(TableContextInvalid):
            resolve_qr_token(first.raw_token)
        self.assertEqual(resolve_qr_token(second.raw_token).table_id, self.table.pk)

    def test_expired_handoff_is_rejected(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        resolved = resolve_qr_token(issued.raw_token)
        TableHandoffCode.objects.filter(table_session_id=resolved.table_session_id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(TableContextInvalid):
            consume_handoff_code(resolved.handoff_code)

    def test_inactive_business_or_table_cannot_resolve(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        self.table.is_active = False
        self.table.save(update_fields=("is_active", "updated_at"))
        with self.assertRaises(TableContextInvalid):
            resolve_qr_token(issued.raw_token)

    def test_revoked_qr_invalidates_existing_handoff(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        resolved = resolve_qr_token(issued.raw_token)
        TableQrCredential.objects.filter(pk=issued.credential_id).update(
            revoked_at=timezone.now()
        )
        with self.assertRaises(TableContextInvalid):
            consume_handoff_code(resolved.handoff_code)

    def test_expired_session_credential_is_rejected(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        resolved = resolve_qr_token(issued.raw_token)
        trusted = consume_handoff_code(resolved.handoff_code)
        TableSession.objects.filter(pk=trusted.table_session_id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(TableContextInvalid):
            resolve_session_credential(trusted.bearer_credential)

    def test_revoked_session_credential_is_rejected(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        resolved = resolve_qr_token(issued.raw_token)
        trusted = consume_handoff_code(resolved.handoff_code)
        TableSession.objects.filter(pk=trusted.table_session_id).update(
            revoked_at=timezone.now()
        )
        with self.assertRaises(TableContextInvalid):
            resolve_session_credential(trusted.bearer_credential)

    def test_inactive_business_cannot_resolve_existing_qr(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        deactivate_business().execute(business_id=self.business.pk)
        with self.assertRaises(TableContextInvalid):
            resolve_qr_token(issued.raw_token)

    def test_inactive_business_cannot_issue_or_rotate_qr(self):
        deactivate_business().execute(business_id=self.business.pk)
        with self.assertRaises(TableContextInvalid):
            issue_qr_credential(
                business_id=self.business.pk,
                table_id=self.table.pk,
            )
        self.assertFalse(TableQrCredential.objects.filter(table=self.table).exists())

    def test_explicit_qr_revocation_invalidates_resolution_and_handoff(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        resolved = resolve_qr_token(issued.raw_token)
        revoke_qr_credential(business_id=self.business.pk, credential_id=issued.credential_id)
        with self.assertRaises(TableContextInvalid):
            resolve_qr_token(issued.raw_token)
        with self.assertRaises(TableContextInvalid):
            consume_handoff_code(resolved.handoff_code)

    def test_session_revocation_is_scoped_to_one_guest(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        first = resolve_qr_token(issued.raw_token)
        second = resolve_qr_token(issued.raw_token)
        first_session = consume_handoff_code(first.handoff_code)
        second_session = consume_handoff_code(second.handoff_code)
        revoke_table_session(business_id=self.business.pk, table_session_id=first_session.table_session_id)
        with self.assertRaises(TableContextInvalid):
            resolve_session_credential(first_session.bearer_credential)
        self.assertEqual(
            resolve_session_credential(second_session.bearer_credential)["table_session_id"],
            second_session.table_session_id,
        )

    def test_table_deactivation_revokes_credentials_and_sessions(self):
        issued = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        resolved = resolve_qr_token(issued.raw_token)
        trusted = consume_handoff_code(resolved.handoff_code)
        deactivate_table(business_id=self.business.pk, table_id=self.table.pk)
        with self.assertRaises(TableContextInvalid):
            resolve_qr_token(issued.raw_token)
        with self.assertRaises(TableContextInvalid):
            resolve_session_credential(trusted.bearer_credential)

    def test_public_admin_services_require_and_enforce_tenant_scope(self):
        other_business = Business.objects.create(name="Unrelated Tenant")

        with self.assertRaises(TableContextInvalid):
            issue_qr_credential(
                business_id=other_business.pk,
                table_id=self.table.pk,
            )
        self.assertFalse(TableQrCredential.objects.filter(table=self.table).exists())

        issued = issue_qr_credential(
            business_id=self.business.pk,
            table_id=self.table.pk,
        )
        with self.assertRaises(TableContextInvalid):
            revoke_qr_credential(
                business_id=other_business.pk,
                credential_id=issued.credential_id,
            )

        resolved = resolve_qr_token(issued.raw_token)
        trusted = consume_handoff_code(resolved.handoff_code)
        with self.assertRaises(TableContextInvalid):
            revoke_table_session(
                business_id=other_business.pk,
                table_session_id=trusted.table_session_id,
            )
        with self.assertRaises(TableContextInvalid):
            deactivate_table(
                business_id=other_business.pk,
                table_id=self.table.pk,
            )

        self.table.refresh_from_db()
        self.assertTrue(self.table.is_active)
        self.assertEqual(
            resolve_session_credential(trusted.bearer_credential)["table_session_id"],
            trusted.table_session_id,
        )

    def test_malformed_tokens_fail_closed(self):
        with self.assertRaises(TableContextInvalid):
            resolve_qr_token("not-a-real-token")
        with self.assertRaises(TableContextInvalid):
            consume_handoff_code("bad")
        with self.assertRaises(TableContextInvalid):
            resolve_session_credential("bad")


@skipUnless(connection.vendor == "postgresql", "PostgreSQL row-lock semantics are required.")
@override_settings(
    TABLE_CONTEXT_HMAC_KEYS={"v1": "k" * 32},
    TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION="v1",
)
class HandoffConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def test_only_one_concurrent_handoff_consumer_succeeds(self):
        business = Business.objects.create(name="Concurrent Handoff Test")
        table = Table.objects.create(business=business, label="T-LOCK")
        issued = issue_qr_credential(business_id=business.pk, table_id=table.pk)
        resolved = resolve_qr_token(issued.raw_token)
        barrier = Barrier(2)

        def consume_once():
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                try:
                    return consume_handoff_code(resolved.handoff_code)
                except TableContextInvalid:
                    return None
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: consume_once(), range(2)))

        self.assertEqual(sum(result is not None for result in results), 1)


    def test_concurrent_qr_rotations_leave_exactly_one_active_credential(self):
        business = Business.objects.create(name="Concurrent QR Rotation Test")
        table = Table.objects.create(business=business, label="T-ROTATE")
        barrier = Barrier(2)

        def issue():
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                return issue_qr_credential(business_id=business.pk, table_id=table.pk)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: issue(), range(2)))

        self.assertEqual(len(results), 2)
        self.assertEqual(
            TableQrCredential.objects.filter(
                table=table, revoked_at__isnull=True
            ).count(),
            1,
        )

    def test_table_deactivation_racing_qr_issue_leaves_no_active_credential(self):
        business = Business.objects.create(name="Concurrent Table Deactivation Test")
        table = Table.objects.create(business=business, label="T-DEACTIVATE")
        barrier = Barrier(2)

        def issue():
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                try:
                    return issue_qr_credential(business_id=business.pk, table_id=table.pk)
                except TableContextInvalid:
                    return None
            finally:
                close_old_connections()

        def deactivate():
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                deactivate_table(business_id=business.pk, table_id=table.pk)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            issue_future = executor.submit(issue)
            deactivate_future = executor.submit(deactivate)
            issue_future.result()
            deactivate_future.result()

        table.refresh_from_db()
        self.assertFalse(table.is_active)
        self.assertFalse(
            TableQrCredential.objects.filter(
                table=table, revoked_at__isnull=True
            ).exists()
        )


    def _assert_qr_scan_fails_after_serialized_mutation(self, mutate):
        business = Business.objects.create(name="QR Bootstrap Race Test")
        table = Table.objects.create(business=business, label="T-QR-RACE")
        issued = issue_qr_credential(business_id=business.pk, table_id=table.pk)
        locator_read = Event()
        mutation_committed = Event()

        from table_context.application.use_cases import TableUnavailable
        from table_context.infrastructure.runtime import build_resolve_qr_token

        class PausingQrRepository:
            def __init__(self, delegate):
                self.delegate = delegate

            def resolve_active_by_digest(self, *, token_digest):
                # Capture a valid locator, then pause before the canonical
                # Business → Table → QR lock/revalidation phase.
                result = self.delegate.resolve_active_by_digest(
                    token_digest=token_digest
                )
                locator_read.set()
                if not mutation_committed.wait(timeout=10):
                    raise AssertionError("Lifecycle mutation did not complete.")
                return result

            def __getattr__(self, name):
                return getattr(self.delegate, name)

        resolver = build_resolve_qr_token()
        resolver.credentials = PausingQrRepository(resolver.credentials)

        def scan():
            close_old_connections()
            try:
                try:
                    return resolver.execute(raw_token=issued.raw_token)
                except TableUnavailable:
                    return None
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as executor:
            scan_future = executor.submit(scan)
            self.assertTrue(locator_read.wait(timeout=10))
            try:
                mutate(business, table, issued)
            finally:
                mutation_committed.set()
            result = scan_future.result(timeout=15)

        self.assertIsNone(
            result,
            "A stale QR locator must fail after the lifecycle mutation commits.",
        )
        self.assertFalse(
            TableSession.objects.filter(qr_credential__table=table).exists(),
            "A rejected stale scan must not create a TableSession.",
        )
        self.assertFalse(
            TableHandoffCode.objects.filter(
                table_session__qr_credential__table=table
            ).exists(),
            "A rejected stale scan must not create a handoff.",
        )

    def test_qr_bootstrap_after_winning_revoke_creates_no_session(self):
        def revoke(business, table, issued):
            revoke_qr_credential(
                business_id=business.pk,
                credential_id=issued.credential_id,
            )

        self._assert_qr_scan_fails_after_serialized_mutation(revoke)

    def test_qr_bootstrap_after_winning_rotation_creates_no_session(self):
        def rotate(business, table, issued):
            replacement = issue_qr_credential(
                business_id=business.pk,
                table_id=table.pk,
            )
            self.assertNotEqual(replacement.credential_id, issued.credential_id)
            self.assertEqual(
                TableQrCredential.objects.filter(
                    table=table, revoked_at__isnull=True
                ).count(),
                1,
            )

        self._assert_qr_scan_fails_after_serialized_mutation(rotate)

    def _assert_handoff_fails_after_serialized_mutation(self, mutate):
        business = Business.objects.create(name="Handoff Lifecycle Race Test")
        table = Table.objects.create(business=business, label="T-HANDOFF-RACE")
        issued = issue_qr_credential(business_id=business.pk, table_id=table.pk)
        resolved = resolve_qr_token(issued.raw_token)
        handoff_locator_read = Event()
        mutation_committed = Event()

        from table_context.application.use_cases import TableUnavailable
        from table_context.infrastructure.runtime import build_consume_handoff_code

        class PausingHandoffRepository:
            def __init__(self, delegate):
                self.delegate = delegate

            def get_unconsumed_by_digest(self, *, code_digests, now):
                # Pause after the untrusted locator read but before the
                # canonical Business → Table → QR → Session → Handoff locks.
                result = self.delegate.get_unconsumed_by_digest(
                    code_digests=code_digests, now=now
                )
                handoff_locator_read.set()
                if not mutation_committed.wait(timeout=10):
                    raise AssertionError("Lifecycle mutation did not complete.")
                return result

            def __getattr__(self, name):
                return getattr(self.delegate, name)

        consumer = build_consume_handoff_code()
        consumer.handoffs = PausingHandoffRepository(consumer.handoffs)

        def consume():
            close_old_connections()
            try:
                try:
                    return consumer.execute(raw_code=resolved.handoff_code)
                except TableUnavailable:
                    return None
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as executor:
            consume_future = executor.submit(consume)
            self.assertTrue(handoff_locator_read.wait(timeout=10))
            try:
                mutate(business, table, resolved)
            finally:
                mutation_committed.set()
            result = consume_future.result(timeout=15)

        self.assertIsNone(
            result,
            "A handoff must not issue a bearer after its lifecycle mutation commits.",
        )
        session = TableSession.objects.get(pk=resolved.table_session_id)
        handoff = TableHandoffCode.objects.get(table_session=session)
        self.assertIsNone(session.session_token_digest)
        self.assertIsNone(handoff.consumed_at)

    def test_handoff_exchange_after_winning_qr_revoke_issues_no_session_bearer(self):
        def revoke_qr(business, table, resolved):
            revoke_qr_credential(
                business_id=business.pk,
                credential_id=TableSession.objects.get(
                    pk=resolved.table_session_id
                ).qr_credential_id,
            )

        self._assert_handoff_fails_after_serialized_mutation(revoke_qr)

    def test_handoff_exchange_after_winning_session_revoke_issues_no_bearer(self):
        def revoke_session(business, table, resolved):
            revoke_table_session(
                business_id=business.pk,
                table_session_id=resolved.table_session_id,
            )

        self._assert_handoff_fails_after_serialized_mutation(revoke_session)



@override_settings(
    TABLE_CONTEXT_HMAC_KEYS={"v1": "k" * 32},
    TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION="v1",
)
class McpGuestTableSessionLookupIntegrationTests(TestCase):
    """Exercise the exact database adapter used by the MCP guest context resolver."""

    def setUp(self):
        self.business = Business.objects.create(name="MCP Guest Lookup Test")
        self.table = Table.objects.create(business=self.business, label="MCP-01")
        issued = issue_qr_credential(
            business_id=self.business.pk, table_id=self.table.pk
        )
        resolved = resolve_qr_token(issued.raw_token)
        trusted = consume_handoff_code(resolved.handoff_code)
        self.session_id = trusted.table_session_id
        self.lookup = DjangoTableSessionLookup()

    def test_returns_only_active_server_derived_session_fields(self):
        result = self.lookup.resolve(table_session_id=str(self.session_id))
        self.assertEqual(
            set(result),
            {"business_id", "table_id", "table_session_id", "expires_at"},
        )
        self.assertEqual(result["business_id"], self.business.pk)
        self.assertEqual(result["table_id"], self.table.pk)
        self.assertEqual(result["table_session_id"], self.session_id)

    def test_revoked_table_session_is_not_resolvable(self):
        revoke_table_session(
            business_id=self.business.pk, table_session_id=self.session_id
        )
        self.assertIsNone(self.lookup.resolve(table_session_id=str(self.session_id)))

    def test_revoked_qr_invalidates_existing_guest_token_context(self):
        credential_id = TableSession.objects.get(pk=self.session_id).qr_credential_id
        revoke_qr_credential(
            business_id=self.business.pk, credential_id=credential_id
        )
        self.assertIsNone(self.lookup.resolve(table_session_id=str(self.session_id)))

    def test_deactivated_table_invalidates_existing_guest_token_context(self):
        deactivate_table(business_id=self.business.pk, table_id=self.table.pk)
        self.assertIsNone(self.lookup.resolve(table_session_id=str(self.session_id)))

    def test_deactivated_business_invalidates_existing_guest_token_context(self):
        deactivate_business().execute(business_id=self.business.pk)
        self.assertIsNone(self.lookup.resolve(table_session_id=str(self.session_id)))

    def test_expired_table_session_is_not_resolvable(self):
        TableSession.objects.filter(pk=self.session_id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertIsNone(self.lookup.resolve(table_session_id=str(self.session_id)))

    def test_unissued_session_is_not_resolvable(self):
        issued = issue_qr_credential(
            business_id=self.business.pk, table_id=self.table.pk
        )
        resolved = resolve_qr_token(issued.raw_token)
        self.assertIsNone(
            self.lookup.resolve(table_session_id=str(resolved.table_session_id))
        )
