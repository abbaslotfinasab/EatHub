from datetime import timedelta

from django.test import SimpleTestCase, override_settings

from table_context.infrastructure.runtime import (
    DjangoCredentialMaterial,
    DjangoSecretMaterial,
    _digest,
    build_consume_handoff_code,
    build_deactivate_table,
    build_issue_qr_credential,
    build_resolve_qr_token,
    build_resolve_session_credential,
    build_revoke_qr_credential,
    build_revoke_table_session,
)


@override_settings(
    TABLE_CONTEXT_HMAC_KEYS={"old": "o" * 32, "active": "a" * 32},
    TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION="active",
    TABLE_CONTEXT_SESSION_TTL_MINUTES=120,
    TABLE_CONTEXT_HANDOFF_TTL_MINUTES=5,
)
class TableContextRuntimeCompositionTests(SimpleTestCase):
    def test_qr_material_returns_raw_value_and_only_keyed_digest(self):
        raw, digest, version = DjangoCredentialMaterial().issue_qr()
        self.assertEqual(version, "active")
        self.assertEqual(len(raw), 43)
        self.assertEqual(digest, _digest("qr", raw, b"a" * 32))
        self.assertNotEqual(raw, digest)

    def test_secret_material_supports_key_rotation_candidates(self):
        material = DjangoSecretMaterial()
        raw, digest, version = material.issue("handoff")
        self.assertEqual(version, "active")
        self.assertEqual(len(raw), 32)
        self.assertIn(digest, material.candidates("handoff", raw))
        self.assertEqual(
            material.candidates("handoff", raw),
            (
                _digest("handoff", raw, b"o" * 32),
                _digest("handoff", raw, b"a" * 32),
            ),
        )

    def test_secret_purposes_are_domain_separated(self):
        material = DjangoSecretMaterial()
        raw, _digest_value, _version = material.issue("session")
        self.assertNotEqual(
            material.candidates("session", raw),
            material.candidates("handoff", raw),
        )

    def test_all_lifecycle_use_cases_have_a_django_composition(self):
        self.assertIsNotNone(build_issue_qr_credential())
        self.assertIsNotNone(build_revoke_qr_credential())
        self.assertIsNotNone(build_deactivate_table())
        self.assertIsNotNone(build_resolve_qr_token())
        self.assertIsNotNone(build_consume_handoff_code())
        self.assertIsNotNone(build_resolve_session_credential())
        self.assertIsNotNone(build_revoke_table_session())

    def test_unsafe_ttl_configuration_fails_closed(self):
        with self.settings(TABLE_CONTEXT_SESSION_TTL_MINUTES=1441):
            with self.assertRaises(RuntimeError):
                build_resolve_qr_token()
        with self.settings(TABLE_CONTEXT_HANDOFF_TTL_MINUTES=16):
            with self.assertRaises(RuntimeError):
                build_resolve_qr_token()
