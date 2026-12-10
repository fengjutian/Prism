from datetime import UTC, datetime

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.tenancy import current_tenant
from app.db.session import Base


def now_utc():
    return datetime.now(UTC)


class TenantScoped(Base):
    """所有带租户的模型的抽象基类。

    用**抽象映射基类**而不是 mixin，是为了让 `with_loader_criteria` 精确地只作用于
    「有租户的实体」。如果把 `Base` 传进去，Tenant 这类全局表也会被纳入，而条件函数
    返回 None 时 SQLAlchemy 生成的是 `WHERE NULL`——那会把表整个滤空。
    """

    __abstract__ = True

    tenant_id: Mapped[str] = mapped_column(String(36), default=current_tenant, nullable=False, index=True)
