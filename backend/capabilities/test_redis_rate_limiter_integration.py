"""Live Redis integration/concurrency tests for the capability token bucket.

These tests are enabled only when CAPABILITY_RATE_LIMIT_TEST_REDIS_URL is set.
CI supplies an isolated Redis 7 service; local runs without Redis skip cleanly.
"""
from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase, skipUnless

from redis import Redis

from capabilities.redis_rate_limiter import RateLimitPolicy, RedisRateLimiter
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    ExecutionContext,
    TenantContext,
)


REDIS_URL = os.environ.get("CAPABILITY_RATE_LIMIT_TEST_REDIS_URL")


@skipUnless(REDIS_URL, "requires CAPABILITY_RATE_LIMIT_TEST_REDIS_URL")
class RedisRateLimiterLiveIntegrationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.client = Redis.from_url(REDIS_URL, decode_responses=False)
        cls.client.ping()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.client.close()
        finally:
            super().tearDownClass()

    def setUp(self):
        self.prefix = f"eathub:rate-limit-test:{uuid.uuid4().hex}"
        self.context = ExecutionContext(
            actor=ActorContext(ActorType.ANONYMOUS_CUSTOMER),
            tenant=TenantContext(business_id="integration-business", table_session_id="integration-session"),
            channel="mcp",
            disclosure_purpose="menu_browsing",
            request_id="integration-request",
            correlation_id="integration-correlation",
        )
        self.limiter = RedisRateLimiter(
            client=self.client,
            policies={"menu.read": RateLimitPolicy(capacity=5, refill_per_second=0.001)},
            key_prefix=self.prefix,
            clock=lambda: 1_800_000_000.0,
        )

    def tearDown(self):
        for key in self.client.scan_iter(match=f"{self.prefix}:*"):
            self.client.delete(key)

    def test_real_redis_token_bucket_is_atomic_under_concurrency(self):
        def attempt(_):
            try:
                self.limiter.check(rate_limit_class="menu.read", context=self.context)
                return "allowed"
            except CapabilityError as exc:
                if exc.code == "RATE_LIMIT_EXCEEDED":
                    return "limited"
                raise

        with ThreadPoolExecutor(max_workers=20) as pool:
            outcomes = list(pool.map(attempt, range(40)))

        self.assertEqual(outcomes.count("allowed"), 5)
        self.assertEqual(outcomes.count("limited"), 35)

    def test_real_redis_backend_failure_fails_closed(self):
        unavailable_client = Redis.from_url(
            "redis://127.0.0.1:1/0",
            socket_connect_timeout=0.1,
            socket_timeout=0.1,
        )
        limiter = RedisRateLimiter(
            client=unavailable_client,
            policies={"menu.read": RateLimitPolicy(capacity=5, refill_per_second=0.001)},
            key_prefix=self.prefix,
            clock=lambda: 1_800_000_000.0,
        )
        try:
            with self.assertRaises(CapabilityError) as raised:
                limiter.check(rate_limit_class="menu.read", context=self.context)
            self.assertEqual(raised.exception.code, "RATE_LIMIT_BACKEND_UNAVAILABLE")
        finally:
            unavailable_client.close()
