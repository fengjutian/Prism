"""网页爬虫页面的请求 / 响应 DTO。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.dto import UtcDatetime


class CrawlJobCreate(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=10)
    max_depth: int = Field(default=2, ge=0, le=3)
    max_pages: int = Field(default=50, ge=1, le=200)
    delay_seconds: float = Field(default=1.0, ge=0, le=10)
    same_origin: bool = True
    respect_robots: bool = True


class CrawlFileRead(BaseModel):
    path: str
    size: int
    modified_at: UtcDatetime


class CrawlJobRead(BaseModel):
    id: str
    status: str
    seed_urls: list[str]
    max_depth: int
    max_pages: int
    delay_seconds: float
    same_origin: bool
    respect_robots: bool
    output_dir: str
    saved_count: int
    failed_count: int
    skipped_count: int
    returncode: int | None = None
    error: str
    created_by: str | None = None
    created_at: UtcDatetime
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None


class CrawlPageRead(BaseModel):
    url: str
    final_url: str = ""
    status: str
    title: str = ""
    http_status: int = 0
    error: str = ""
    depth: int = 0
    html_path: str = ""
    text_path: str = ""


class CrawlJobDetail(CrawlJobRead):
    log_tail: str = ""
    files: list[CrawlFileRead] = Field(default_factory=list)
    pages: list[CrawlPageRead] = Field(default_factory=list)
