"""工具目录的请求/响应结构。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ToolCatalogWrite(BaseModel):
    """建一个自定义工具目录。"""

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    # 目录里的工具名。引用了注册表里没有的名字 → 422（不静默忽略）。
    tool_names: list[str] = Field(default_factory=list, max_length=50)


class ToolCatalogRead(BaseModel):
    """一个工具目录。"""

    id: str
    name: str
    description: str
    is_builtin: bool
    tool_names: list[str]
    created_at: str
    updated_at: str


class ToolCatalogListRead(BaseModel):
    items: list[ToolCatalogRead]


class ToolCatalogApply(BaseModel):
    """把目录应用到某个 Agent。"""

    agent_id: str = Field(min_length=1, max_length=64)


class ToolCatalogApplyRead(BaseModel):
    """应用结果：Agent 现在绑定了哪些工具。"""

    agent_id: str
    catalog_id: str
    tool_names: list[str]
