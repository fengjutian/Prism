"""专家市场的请求 / 响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.dto import UtcDatetime


class ExpertPackageRead(BaseModel):
    id: str
    name: str
    description: str
    author: str | None = None
    latest_version: str | None = None
    signed: bool = False
    installed_version: str | None = None
    updated_at: UtcDatetime


class ExpertVersionRead(BaseModel):
    version: str
    sha256: str
    size_bytes: int
    signed: bool
    created_at: UtcDatetime


class ExpertPackageDetail(BaseModel):
    package: ExpertPackageRead
    versions: list[ExpertVersionRead]


class ExpertPublishResult(BaseModel):
    name: str
    version: str
    sha256: str
    signed: bool
    package_id: str
    version_id: str


class ExpertInstallRequest(BaseModel):
    version: str | None = Field(default=None, max_length=40)


class ExpertInstallResult(BaseModel):
    package: str
    version: str
    agents: int
    skills: int
    installation_id: str


class ExpertUninstallResult(BaseModel):
    package: str
    deleted: list[str]
    skipped: list[str]
