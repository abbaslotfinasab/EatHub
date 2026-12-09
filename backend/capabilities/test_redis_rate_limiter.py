from unittest import TestCase
from unittest.mock import Mock

from capabilities.redis_rate_limiter import RateLimitPolicy, RedisRateLimiter
from capabilities.types import (
    ActorContext, ActorType, CapabilityError, ExecutionContext, TenantContext,
)


class RedisRateLimiterTests(TestCase):
    def setUp(self):
        self.client = Mock()
        self.clock = Mock(return_value=1000.0)
        self.context = ExecutionContext(
            actor=ActorContext(ActorType.ANONYMOUS_CUSTOMER),
            tenant=TenantContext(business_id="business-1", table_session_id="session-1"),
            channel="mcp",
            disclosure_purpose="menu_browsing",
            request_id="request-1",
            correlation_id="correlation-1",
        )
        self.policy = RateLimitPolicy(capacity=10, refill_per_second=1.0)

    def test_calls_atomic_script_with_trusted_context_key(self):
        self.client.eval.return_value = [1, 9]
        limiter = RedisRateLimiter(
            client=self.client, policies={"menu.read": self.policy}, clock=self.clock,
        )
        limiter.check(rate_limit_class="menu.read", context=self.context)
        args = self.client.eval.call_args.args
        self.assertEqual(args[1], 1)
        self.assertIn("menu.read:", args[2])
        self.assertNotIn("session-1", args[2])
        self.assertEqual(args[3], 1000.0)

    def test_guest_session_has_an_independent_bucket(self):
        other = ExecutionContext(
            actor=self.context.actor,
            tenant=TenantContext(business_id="business-1", table_session_id="session-2"),
            channel="mcp", disclosure_purpose="menu_browsing",
            request_id="request-2", correlation_id="correlation-2",
        )
        first_key = RedisRateLimiter._identity(self.context)
        second_key = RedisRateLimiter._identity(other)
        self.assertNotEqual(first_key, second_key)

    def test_missing_policy_fails_closed(self):
        limiter = RedisRateLimiter(client=self.client, policies={}, clock=self.clock)
        with self.assertRaises(CapabilityError) as raised:
            limiter.check(rate_limit_class="unconfigured", context=self.context)
        self.assertEqual(raised.exception.code, "RATE_LIMIT_POLICY_UNAVAILABLE")
        self.client.eval.assert_not_called()

    def test_backend_failure_fails_closed(self):
        self.client.eval.side_effect = OSError("redis unavailable")
        limiter = RedisRateLimiter(
            client=self.client, policies={"menu.read": self.policy}, clock=self.clock,
        )
        with self.assertRaises(CapabilityError) as raised:
            limiter.check(rate_limit_class="menu.read", context=self.context)
        self.assertEqual(raised.exception.code, "RATE_LIMIT_BACKEND_UNAVAILABLE")

    def test_exhausted_bucket_is_retryable_rate_limit_error(self):
        self.client.eval.return_value = [0, 0]
        limiter = RedisRateLimiter(
            client=self.client, policies={"menu.read": self.policy}, clock=self.clock,
        )
        with self.assertRaises(CapabilityError) as raised:
            limiter.check(rate_limit_class="menu.read", context=self.context)
        self.assertEqual(raised.exception.code, "RATE_LIMIT_EXCEEDED")
        self.assertTrue(raised.exception.retryable)


class RateLimitPolicyTests(TestCase):
    def test_policy_requires_explicit_positive_configuration(self):
        with self.assertRaises(ValueError):
            RateLimitPolicy.from_mapping({"capacity": 0, "refill_per_second": 1})
        with self.assertRaises(ValueError):
            RateLimitPolicy.from_mapping({"capacity": 1, "refill_per_second": 1, "cost": 2})

    def test_policy_accepts_explicit_configuration(self):
        self.assertEqual(
            RateLimitPolicy.from_mapping({"capacity": 12, "refill_per_second": 0.5}),
            RateLimitPolicy(capacity=12, refill_per_second=0.5, cost=1),
        )

    def test_policy_rejects_non_finite_refill_rates(self):
        for refill in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(refill=refill):
                with self.assertRaises(ValueError):
                    RateLimitPolicy.from_mapping({
                        "capacity": 12,
                        "refill_per_second": refill,
                    })

    def test_policy_rejects_refill_rate_that_overflows_float(self):
        with self.assertRaises(ValueError):
            RateLimitPolicy.from_mapping({
                "capacity": 12,
                "refill_per_second": 10 ** 10000,
            })
