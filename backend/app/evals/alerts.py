import asyncio
import json
import os
from datetime import UTC

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.helpers import get_or_404
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.evaluations import EvaluationAlert, EvaluationJob, EvaluationRule, EvaluationSuite, now_utc
from app.services.identity.tenants import get_tenant


def destination(tenant: str):
    try:
        config = json.loads(os.getenv("PRISM_EVAL_WEBHOOKS", "{}"))
        url = httpx.URL(config[tenant])
        if url.scheme == "https" and url.host and not url.userinfo:
            return url
    except (ValueError, KeyError, TypeError, httpx.InvalidURL):
        pass
    return None


def find_rule(db: Session, suite: str, agent: str):
    return db.scalar(
        select(EvaluationRule).where(EvaluationRule.suite_id == suite, EvaluationRule.agent_id == agent)
    )


def muted(rule: EvaluationRule):
    return rule.muted_until is not None and rule.muted_until.replace(tzinfo=UTC) > now_utc()


def record_alert(db: Session, job: EvaluationJob, timeout: bool = False):
    rule = find_rule(db, job.suite_id, job.agent_id)
    if not rule or not rule.enabled:
        return
    # 套件没了就算不出用例总数，阈值无从判定。这是数据不一致，不能默默放过：
    # 沿用 API 层同一个 get_or_404，缺什么说什么（旧代码在这里抛 AttributeError，
    # 崩是照崩，只是现在说得清是哪条数据缺失）。
    suite = get_or_404(db, EvaluationSuite, job.suite_id, "EvaluationSuite")
    total = len(suite.content["cases"])
    passed = sum(not r["failures"] for r in job.results)
    error = timeout or any("execution" in r["failures"] for r in job.results)
    if not error and passed * 100 >= rule.threshold * total:
        return
    payload = {
        "job_id": job.id,
        "suite_id": job.suite_id,
        "agent_id": job.agent_id,
        "reason": "timeout" if timeout else "execution" if error else "threshold",
        "passed": passed,
        "total": total,
        "threshold": rule.threshold,
    }
    delivery = "muted" if muted(rule) else "pending" if rule.webhook else "local"
    db.add(EvaluationAlert(id=job.id, rule_id=rule.id, payload=payload, delivery=delivery))


async def deliver_one():
    with SessionLocal() as db:
        row = db.execute(
            select(EvaluationAlert.id, EvaluationAlert.tenant_id)
            .where(EvaluationAlert.delivery == "pending")
            .order_by(EvaluationAlert.created_at)
            .limit(1)
            .execution_options(include_all_tenants=True)
        ).first()
    if not row:
        return
    token = set_tenant(row.tenant_id)
    try:
        with SessionLocal() as db:
            claimed = db.execute(
                update(EvaluationAlert)
                .where(
                    EvaluationAlert.id == row.id,
                    EvaluationAlert.tenant_id == row.tenant_id,
                    EvaluationAlert.delivery == "pending",
                )
                .values(delivery="sending")
            )
            if claimed.rowcount != 1:
                return
            event = db.get(EvaluationAlert, row.id)
            rule = db.get(EvaluationRule, event.rule_id)
            tenant = get_tenant(db, row.tenant_id)
            if not tenant or tenant.status != "active" or not rule.enabled or not rule.webhook or muted(rule):
                event.delivery = "muted"
                db.commit()
                return
            payload = event.payload
            db.commit()
        url = destination(row.tenant_id)
        status = "failed"
        if url:
            try:
                async with (
                    asyncio.timeout(6),
                    httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client,
                    client.stream("POST", url, json=payload) as response,
                ):
                    if response.is_success:
                        status = "sent"
            except (httpx.HTTPError, TimeoutError):
                pass
        with SessionLocal() as db:
            db.get(EvaluationAlert, row.id).delivery = status
            db.commit()
    finally:
        reset_tenant(token)
