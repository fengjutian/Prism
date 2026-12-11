"""分页参数的唯一定义处。

以前 `DEFAULT_PAGE_SIZE` / `MAX_PAGE_SIZE` 在 14 个模块里各写一遍，改上限要改
14 处，而且漏一处不会报错——只是那个列表的边界悄悄和别人不一样。

用 `PageParams` 依赖而不是在每个函数签名里写两行 `Query(...)`：

```python
@router.get("/things", response_model=Page[ThingRead])
def list_things(page: PageParams = Depends(), ...):
    return Page[ThingRead](items=as_read(ThingRead, items), total=total, limit=page.limit, offset=page.offset)
```

生成的 OpenAPI 参数与手写 `Query` 完全一致（名字、默认值、上下界都不变）。
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Query

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


@dataclass(frozen=True)
class PageParams:
    """列表端点的标准分页参数。"""

    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    offset: int = Query(0, ge=0)
