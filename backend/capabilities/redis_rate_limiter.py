from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Mapping

from capabilities.types import CapabilityError, ExecutionContext


_TOKEN_BUCKET_SCRIPT = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local capacity = tonumber(ARGV[2])
local refill_rate = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local ttl = tonumber(ARGV[5])
local state = redis.call('HMGET', key, 'tokens', 'updated_at')
local tokens = tonumber(state[1])
local updated_at = tonumber(state[2])
if tokens == nil then
  tokens = capacity
  updated_at = now
end
local elapsed = math.max(0, now - updated_at)
tokens = math.min(capacity, tokens + elapsed * refill_rate)
local allowed = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
end
redis.call('HSET', key, 'tokens', tokens, 'updated_at', now)
redis.call('EXPIRE', key, ttl)
return {allowed, tokens}
"""


@dataclass(frozen=True)
class RateLimitPolicy:
    capacity: int
    refill_per_second: float
    cost: int = 1

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "RateLimitPolicy":
        try:
            capacity = value["capacity"]
            refill = value["refill_per_second"]
            cost = value.get("cost", 1)
        except (KeyError, TypeError):
            raise ValueError("Rate-limit policy requires capacity and refill_per_second.")
        if (isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1
                or isinstance(cost, bool) or not isinstance(cost, int) or cost < 1
                or isinstance(refill, bool) or not isinstance(refill, (int, float))):
            raise ValueError("Rate-limit capacity, refill rate and cost must be positive numbers.")
        try:
            refill_value = float(refill)
        except (OverflowError, TypeError, ValueError) as exc:
            raise ValueError("Rate-limit refill rate must be finite and positive.") from exc
        if not math.isfinite(refill_value) or refill_value <= 0:
            raise ValueError("Rate-limit refill rate must be finite and positive.")
        if cost > capacity:
            raise ValueError("Rate-limit cost cannot exceed bucket capacity.")
        return cls(capacity=capacity, refill_per_second=refill_value, cost=cost)


class RedisRateLimiter:
    """Atomic Redis token bucket keyed exclusively by server-resolved execution context."""

    def __init__(self, *, client: Any, policies: Mapping[str, RateLimitPolicy],
                 key_prefix: str = "eathub:capability-rate-limit", clock=None):
        self._client = client
        self._policies = dict(policies)
        self._key_prefix = key_prefix
        self._clock = clock or __import__("time").time

    @staticmethod
    def _identity(context: ExecutionContext) -> str:
        actor = context.actor
        tenant = context.tenant
        identity = {
            "actor_type": actor.actor_type.value,
            "actor_id": actor.actor_id,
            "business_id": tenant.business_id,
            "table_session_id": tenant.table_session_id,
        }
        canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def check(self, *, rate_limit_class: str, context: ExecutionContext) -> None:
        policy = self._policies.get(rate_limit_class)
        if policy is None:
            raise CapabilityError(
                "RATE_LIMIT_POLICY_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        try:
            identity = self._identity(context)
            key = f"{self._key_prefix}:{rate_limit_class}:{identity}"
            ttl = max(1, int((policy.capacity / policy.refill_per_second) * 2) + 1)
            result = self._client.eval(
                _TOKEN_BUCKET_SCRIPT, 1, key, float(self._clock()),
                policy.capacity, policy.refill_per_second, policy.cost, ttl,
            )
            allowed = int(result[0])
        except CapabilityError:
            raise
        except Exception as exc:
            raise CapabilityError(
                "RATE_LIMIT_BACKEND_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            ) from exc
        if allowed != 1:
            raise CapabilityError(
                "RATE_LIMIT_EXCEEDED",
                "The request rate limit has been exceeded.",
                retryable=True,
            )


def build_redis_rate_limiter():
    """Build the production adapter from explicit Django settings; never invent quotas."""
    from django.conf import settings
    from redis import Redis

    redis_url = getattr(settings, "CAPABILITY_RATE_LIMIT_REDIS_URL", None)
    raw_policies = getattr(settings, "CAPABILITY_RATE_LIMIT_POLICIES", {})
    if not redis_url or not isinstance(raw_policies, Mapping) or not raw_policies:
        raise CapabilityError(
            "RATE_LIMIT_BACKEND_UNAVAILABLE",
            "Capability execution is temporarily unavailable.",
            retryable=True,
        )
    try:
        policies = {
            name: RateLimitPolicy.from_mapping(value)
            for name, value in raw_policies.items()
            if isinstance(name, str) and name
        }
        if len(policies) != len(raw_policies):
            raise ValueError("Rate-limit policy names must be non-empty strings.")
        client = Redis.from_url(redis_url, decode_responses=False)
    except Exception as exc:
        raise CapabilityError(
            "RATE_LIMIT_BACKEND_UNAVAILABLE",
            "Capability execution is temporarily unavailable.",
            retryable=True,
        ) from exc
    return RedisRateLimiter(client=client, policies=policies)
