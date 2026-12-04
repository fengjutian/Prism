"""v1 端点层：一个子包 = 一个限界上下文。

约定（`tests/platform/test_api_layout.py` 会检查）：

- 包内 `__init__.py` 只做路由组装，不写端点；
- 端点模块只做四件事：校验、授权、调 `app/services/`、返回 DTO；
- `include_router` 只出现在本层各包的 `__init__.py` 与 `app/api/router.py`；
- 文件名不再带 `_routes` 后缀——进了包之后「这是路由」由目录表达。
"""
