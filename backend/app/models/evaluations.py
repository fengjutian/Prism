from datetime import datetime
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import TenantScoped, now_utc


class EvaluationSuite(TenantScoped):
    __tablename__ = "evaluation_suites"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    content: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class EvaluationJob(TenantScoped):
    __tablename__ = "evaluation_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    suite_id: Mapped[str] = mapped_column(ForeignKey("evaluation_suites.id"))
    agent_id: Mapped[str] = mapped_column(String(36))
    key_id: Mapped[str] = mapped_column(String(36))
    user_id: Mapped[str] = mapped_column(String(64))
    threshold: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), index=True)
    schedule: Mapped[str | None] = mapped_column(String(120))
    plan_id: Mapped[str | None] = mapped_column(String(36), index=True)
    next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    results: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class EvaluationRule(TenantScoped):
    __tablename__ = "evaluation_rules"
    __table_args__ = (UniqueConstraint("tenant_id", "suite_id", "agent_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    suite_id: Mapped[str] = mapped_column(String(36))
    agent_id: Mapped[str] = mapped_column(String(36))
    threshold: Mapped[int]
    enabled: Mapped[bool]
    webhook: Mapped[bool]
    muted_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationAlert(TenantScoped):
    __tablename__ = "evaluation_alerts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    rule_id: Mapped[str] = mapped_column(ForeignKey("evaluation_rules.id"), index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    delivery: Mapped[str] = mapped_column(String(16), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
