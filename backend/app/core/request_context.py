"""跨请求的关联标识：request_id 与 run_id。

放在 contextvar 里，这样日志 Formatter、异常处理器和业务代码都能取到同一个值，
不必层层传参。
"""

from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.security import Principal

# 每个 HTTP 请求一个；也接受客户端通过 X-Request-ID 传入，便于链路串联。
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

# 每次 Agent 运行（一次 respond 调用）一个；后续 V0.2 的 Run/Event 持久化会复用它。
run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)

# 当前请求的操作主体（API Key id）。由鉴权依赖写入，供 Run/审计使用。
principal_key_id_var: ContextVar[str | None] = ContextVar("principal_key_id", default=None)
principal_var: ContextVar["Principal | None"] = ContextVar("principal", default=None)

# 当前运行没有可交互的用户（例如工作流节点）。headless 下 ask_user_question
# 不再暂停等回答，而是走工具内置兜底，让模型基于假设继续。
headless_run_var: ContextVar[bool] = ContextVar("headless_run", default=False)

# 当前请求的界面语言（"zh" / "en"）。由 RequestContextMiddleware 从 Accept-Language
# 解析后写入，请求结束时成对 reset——不 reset 会串到下一个请求。
locale_var: ContextVar[str | None] = ContextVar("locale", default=None)

# 服务端偏好里的语言（Preference["language"]）：优先级高于 Accept-Language 头。
# 由鉴权依赖解析出「人」之后写入（见 app/core/i18n.py 的 apply_preference_locale）。
preference_locale_var: ContextVar[str | None] = ContextVar("preference_locale", default=None)
