"""Public SkillHub.cn catalog and bounded ZIP downloads."""

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.errors import AppError, ErrorCode
from app.services.skills_catalog.skill_package import MAX_PACKAGE_BYTES

BASE = "https://api.skillhub.cn"
ZIP_HOSTS = {
    "skillhub-1388575217.cos.accelerate.myqcloud.com",
    "skillhub-1388575217.cos.ap-guangzhou.myqcloud.com",
}


class OnlineSkill(BaseModel):
    slug: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
    name: str
    description: str | None = None
    version: str | None = None


class Catalog(BaseModel):
    skills: list[OnlineSkill]
    total: int


class CatalogResponse(BaseModel):
    code: int
    data: Catalog


def unavailable() -> AppError:
    return AppError(ErrorCode.INTERNAL_ERROR, "无法读取 SkillHub.cn，请稍后重试", status_code=502)


async def search(keyword: str, page: int) -> Catalog:
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
            response = await client.get(
                f"{BASE}/api/skills",
                params={
                    "keyword": keyword,
                    "page": page,
                    "pageSize": 20,
                    "sortBy": "score" if keyword else "downloads",
                    "order": "desc",
                },
            )
            response.raise_for_status()
            catalog = CatalogResponse.model_validate(response.json())
    except (httpx.HTTPError, ValueError, ValidationError):
        raise unavailable() from None
    if catalog.code != 0:
        raise unavailable()
    return catalog.data


async def download(slug: str, version: str) -> bytes:
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
            async with client.stream(
                "GET",
                f"{BASE}/api/v1/download",
                params={
                    "slug": slug,
                    "version": version,
                },
            ) as redirect:
                if redirect.status_code != 302 or "location" not in redirect.headers:
                    raise unavailable()
                url = httpx.URL(redirect.headers["location"])
            if url.scheme != "https" or url.host not in ZIP_HOSTS or url.userinfo or url.port not in (None, 443):
                raise unavailable()
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    if len(data) + len(chunk) > MAX_PACKAGE_BYTES:
                        raise AppError(ErrorCode.VALIDATION_ERROR, "技能包超过体积上限", status_code=413)
                    data.extend(chunk)
                return bytes(data)
    except (httpx.HTTPError, httpx.InvalidURL):
        raise unavailable() from None
