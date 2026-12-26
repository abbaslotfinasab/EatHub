"""Live HTTPS transport tests for the provider-neutral PyJWKClient validator."""
from __future__ import annotations

import json
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from unittest import TestCase

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from jwt import PyJWKClient

from mcp_oauth_server.signing import SigningKey, build_jwks
from mcp_sdk_spike.jwks_token_validator import JwksAccessTokenValidator, JwksValidationConfig
from mcp_sdk_spike.token_validation_contract import AccessTokenValidationError

ISSUER = "https://issuer.example.test/o"
AUDIENCE = "https://mcp.example.test"
CLIENT_ID = "live-https-jwks-test-client"
SCOPE = "eathub:mcp:read"


def _make_certificate(private_key):
    now = datetime.now(timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    return (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(private_key, hashes.SHA256())
    )


class LiveHttpsJwksTransportTests(TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.ca_path = f"{self.temp_dir.name}/test-ca.pem"
        cert_path = f"{self.temp_dir.name}/server-cert.pem"
        key_path = f"{self.temp_dir.name}/server-key.pem"
        tls_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cert = _make_certificate(tls_key)
        cert_pem = cert.public_bytes(serialization.Encoding.PEM)
        key_pem = tls_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        for path, data in ((self.ca_path, cert_pem), (cert_path, cert_pem), (key_path, key_pem)):
            with open(path, "wb") as target:
                target.write(data)

        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.signing_key = SigningKey("live-https-jwks-key-1", self.private_key)
        self.jwks = build_jwks([self.signing_key])
        self.request_count = 0
        self.lock = threading.Lock()
        test_case = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/.well-known/jwks.json":
                    self.send_error(404)
                    return
                with test_case.lock:
                    test_case.request_count += 1
                body = json.dumps(test_case.jwks, separators=(",", ":")).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/jwk-set+json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=60")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format, *_args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_context.minimum_version = ssl.TLSVersion.TLSv1_2
        tls_context.load_cert_chain(cert_path, key_path)
        self.server.socket = tls_context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

        self.url = f"https://localhost:{self.port}/.well-known/jwks.json"
        self.config = JwksValidationConfig(
            issuer=ISSUER, audience=AUDIENCE, jwks_url=self.url,
            allowed_algorithms=frozenset({"RS256"}),
            accepted_token_types=frozenset({"at+jwt"}),
            leeway_seconds=0, max_token_lifetime_seconds=900,
            jwks_cache_seconds=60, network_timeout_seconds=2,
        )

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.assertFalse(self.thread.is_alive())

    def _validator(self, trusted):
        context = ssl.create_default_context(cafile=self.ca_path) if trusted else None
        client = PyJWKClient(
            self.url, cache_keys=True, lifespan=60, timeout=2, ssl_context=context,
            # PyJWT intentionally rate-limits unknown-kid refreshes after a successful
            # fetch. Disable that cooldown only in this focused transport test so the
            # forced-refresh path is exercised deterministically.
            cooldown_duration=0,
        )
        return JwksAccessTokenValidator(config=self.config, jwks_client=client)

    def _token(self, kid):
        now = int(time.time())
        claims = {
            "iss": ISSUER, "sub": "42", "aud": AUDIENCE,
            "iat": now, "exp": now + 300, "jti": f"live-jwks-{kid}",
            "client_id": CLIENT_ID, "scope": SCOPE,
            "principal_kind": "restaurant_member",
        }
        return jwt.encode(
            claims, self.private_key, algorithm="RS256",
            headers={"typ": "at+jwt", "kid": kid},
        )

    def test_pyjwt_fetches_and_verifies_real_jwks_over_trusted_https(self):
        principal = self._validator(True).validate_access_token(
            bearer_token=self._token(self.signing_key.key_id),
            expected_issuer=ISSUER, expected_audience=AUDIENCE,
        )
        self.assertEqual(principal.subject, "42")
        self.assertEqual(principal.client_id, CLIENT_ID)
        self.assertEqual(principal.scopes, frozenset({SCOPE}))
        self.assertEqual(self.request_count, 1)

    def test_unknown_kid_refreshes_live_https_jwks_then_fails_closed(self):
        with self.assertRaises(AccessTokenValidationError):
            self._validator(True).validate_access_token(
                bearer_token=self._token("not-published-in-jwks"),
                expected_issuer=ISSUER, expected_audience=AUDIENCE,
            )
        self.assertGreaterEqual(self.request_count, 2)

    def test_untrusted_tls_certificate_is_rejected(self):
        with self.assertRaises(AccessTokenValidationError):
            self._validator(False).validate_access_token(
                bearer_token=self._token(self.signing_key.key_id),
                expected_issuer=ISSUER, expected_audience=AUDIENCE,
            )
        self.assertEqual(self.request_count, 0)
