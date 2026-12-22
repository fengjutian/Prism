"""Gateway admission and per-upstream chargeback. One Redis hash per UTC tenant day."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from datetime import UTC, date, datetime
from functools import lru_cache
from typing import Any
from uuid import uuid4

from redis import Redis
from redis.exceptions import WatchError

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.services.usage_reporting.pricing import current_price_table
from app.services.usage_reporting.quota import QuotaScope

logger = logging.getLogger(__name__)


@lru_cache(maxsize=2)
def _client(url: str) -> Any:
    if not url:
        raise RuntimeError("MODEL_GOVERNANCE requires REDIS_URL")
    return Redis.from_url(
        url, decode_responses=True, socket_timeout=1, socket_connect_timeout=1, retry_on_timeout=False
    )


def _key(tenant: str, day: date) -> str:
    return f"agent-os:gateway-cost:{day.isoformat()}:{tenant}"


def _unavailable():
    return AppError(ErrorCode.MODEL_UNAVAILABLE, "Gateway budget ledger unavailable", status_code=503)


class Governance:
    def __init__(self, scope: QuotaScope | None, prompt: int, output: int):
        scope = scope or QuotaScope()
        self.tenant = scope.tenant_id or current_tenant()
        self.policy = settings.model_governance.get(self.tenant) or settings.model_governance.get("*")
        self.key = _key(self.tenant, datetime.now(UTC).date())
        self.prompt = prompt
        self.output = output
        self.department = "unallocated"
        if self.policy:
            self.table = current_price_table()
            for kind, ident in scope.chain():
                if kind in ("key", "user", "agent"):
                    department = self.policy.departments.get(f"{kind}:{ident}")
                    if department:
                        self.department = department
                        break

    def quote(self, candidate):
        price = self.table.prices.get(candidate.breaker_key) or self.table.price_for(candidate.upstream_model)
        if price and all(v.is_finite() and v >= 0 for v in (price.input_per_million, price.output_per_million)):
            return price
        return None

    def rank(self, candidates):
        policy = self.policy
        if not policy or policy.strategy == "ordered":
            return candidates

        def score(c):
            p = self.quote(c)
            amount = p.cost_micros(self.prompt, self.output) if p else float("inf")
            quality = policy.quality.get(c.breaker_key, -1)
            return (amount, -quality) if policy.strategy == "cost" else (-quality, amount)

        return tuple(sorted(candidates, key=score))

    async def admit(self, candidate):
        task = asyncio.create_task(asyncio.to_thread(self.reserve, candidate))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            charge = await task
            if charge is not None:
                await asyncio.to_thread(charge.finish, None, False)
            raise

    def reserve(self, candidate):
        if not self.policy:
            return None
        hold = Charge(self, candidate)
        try:
            hold.reserve()
        except AppError:
            raise
        except Exception as exc:
            raise _unavailable() from exc
        return hold


class Charge:
    def __init__(self, owner, candidate):
        self.owner = owner
        self.route = candidate.breaker_key
        self.price = owner.quote(candidate)
        self.tokens = owner.prompt + owner.output
        self.cost = self.price.cost_micros(owner.prompt, owner.output) if self.price else None
        self.field = "hold:" + uuid4().hex

    def reserve(self):
        g = self.owner
        policy = g.policy
        if self.cost is None and policy.daily_cost_micros is not None:
            raise AppError(ErrorCode.QUOTA_EXCEEDED, "Missing upstream price", status_code=429)
        with _client(settings.redis_url).pipeline() as pipe:
            for _ in range(16):
                try:
                    pipe.watch(g.key)
                    tokens, held, cost, pending, currency = pipe.hmget(
                        g.key, ["tokens", "held_tokens", "cost", "held_cost", "currency"]
                    )
                    if currency and currency != g.table.currency:
                        raise _unavailable()
                    for value, limit, unit in [
                        (int(tokens or 0) + int(held or 0) + self.tokens, policy.daily_tokens, "tokens"),
                        (int(cost or 0) + int(pending or 0) + (self.cost or 0), policy.daily_cost_micros, "cost"),
                    ]:
                        if limit is not None and value > limit:
                            raise AppError(
                                ErrorCode.QUOTA_EXCEEDED, f"Tenant daily {unit} budget exceeded", status_code=429
                            )
                    pipe.multi()
                    pipe.hset(g.key, mapping={self.field: 1, "currency": g.table.currency})
                    pipe.hincrby(g.key, "held_tokens", self.tokens)
                    pipe.hincrby(g.key, "held_cost", self.cost or 0)
                    pipe.expire(g.key, 32 * 86400)
                    pipe.execute()
                    return
                except WatchError:
                    continue
        raise _unavailable()

    def finish(self, reply, emitted: bool):
        """Close once. Without a receipt, charge the estimate only if output started."""
        try:
            self._finish(reply, emitted)
        except Exception:
            logger.exception("gateway_settlement_failed tenant=%s hold=%s", self.owner.tenant, self.field)

    def _finish(self, reply, emitted):
        g = self.owner
        reported = reply is not None and reply.prompt_tokens is not None and reply.completion_tokens is not None
        tokens, cost = self.tokens, self.cost
        if reported:
            tokens = max(0, reply.prompt_tokens) + max(0, reply.completion_tokens)
            cost = self.price.cost_micros(reply.prompt_tokens, reply.completion_tokens) if self.price else None
        group = "group:" + json.dumps([g.department, self.route], ensure_ascii=False)
        with _client(settings.redis_url).pipeline() as pipe:
            for _ in range(16):
                try:
                    pipe.watch(g.key)
                    marker, raw = pipe.hmget(g.key, [self.field, group])
                    if not marker:
                        return
                    stats = json.loads(raw or "{}")
                    reasons = []
                    if emitted:
                        for metric, value in (
                            ("calls", 1),
                            ("tokens", tokens),
                            ("estimated", int(not reported)),
                            ("unpriced", int(cost is None)),
                        ):
                            stats[metric] = stats.get(metric, 0) + value
                        if cost is not None:
                            policy = g.policy
                            n = stats.get("priced", 0)
                            total = stats.get("cost_micros", 0)
                            if policy.alert_cost_micros is not None and cost >= policy.alert_cost_micros:
                                reasons.append("threshold")
                            if n >= policy.min_samples and cost * n > policy.spike_multiple * total:
                                reasons.append("spike")
                            if cost > self.cost:
                                reasons.append("above_reservation")
                            stats.update(priced=n + 1, cost_micros=total + cost)
                            if reasons:
                                stats["alerts"] = stats.get("alerts", 0) + 1
                                stats["last_alert"] = {
                                    "reasons": reasons,
                                    "cost_micros": cost,
                                    "at": datetime.now(UTC).isoformat(),
                                }
                    else:
                        stats["failed_attempts"] = stats.get("failed_attempts", 0) + 1
                    pipe.multi()
                    pipe.hdel(g.key, self.field)
                    pipe.hincrby(g.key, "held_tokens", -self.tokens)
                    pipe.hincrby(g.key, "held_cost", -(self.cost or 0))
                    pipe.hset(g.key, group, json.dumps(stats))
                    if emitted:
                        pipe.hincrby(g.key, "tokens", tokens)
                        pipe.hincrby(g.key, "cost", cost or 0)
                    pipe.execute()
                    if reasons:
                        logger.warning(
                            "gateway_cost_anomaly tenant=%s group=%s cost_micros=%s reasons=%s",
                            g.tenant,
                            group,
                            cost,
                            reasons,
                        )
                    return
                except WatchError:
                    continue
        raise _unavailable()


def cost_report(tenant: str, day: date):
    data = _client(settings.redis_url).hgetall(_key(tenant, day))
    rows = []
    for field, value in data.items():
        if field.startswith("group:"):
            department, model = json.loads(field[6:])
            rows.append({"department": department, "route": model, **json.loads(value)})
    return {
        "tenant": tenant,
        "day": day.isoformat(),
        "currency": data.get("currency"),
        **{k: int(data.get(k, 0)) for k in ("tokens", "cost", "held_tokens", "held_cost")},
        "groups": rows,
    }


def candidate_comparison(gov, candidates):
    rows = []
    for candidate in gov.rank(candidates):
        price = gov.quote(candidate)
        rows.append(
            {
                "route": candidate.breaker_key,
                "quality": gov.policy.quality.get(candidate.breaker_key),
                "input_per_million": str(price.input_per_million) if price else None,
                "output_per_million": str(price.output_per_million) if price else None,
            }
        )
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Trusted operator model cost report")
    parser.add_argument("tenant")
    parser.add_argument("--day", type=date.fromisoformat, default=datetime.now(UTC).date())
    parser.add_argument("--model", help="Compare configured candidates for a logical model")
    args = parser.parse_args()
    report = cost_report(args.tenant, args.day)
    if args.model:
        from app.services.model_providers.registry import get_registry

        gov = Governance(QuotaScope(tenant_id=args.tenant), 1000, 1000)
        if not gov.policy:
            parser.error("Tenant has no governance policy")
        report["current_candidates"] = candidate_comparison(gov, get_registry().candidates(args.model))
    print(json.dumps(report, ensure_ascii=False, indent=2))
