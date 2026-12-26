"""「授权电脑操作」与「屏幕视觉理解」的服务层。

这两个能力（内部编号 233 / 234）有一个共同点：**它们的手伸到了用户的真实桌面上**。
截屏能把桌面的内容读回模型，键鼠注入能把模型的动作送到用户面前。与其它工具
相比，这是平台上执行权限最高的一档，因此治理姿态必须先立住：

- **默认关闭**：``settings.computer_enabled`` 默认为 False，工具一个都不注册；
- **必须有授权**：键鼠输入没有有效授权时一律拒绝，截屏与键鼠**分开授权**——
  能看屏幕不等于能敲键盘；
- **授权必须有界**：授权绑定可操作的窗口、带有有效期、可以显式撤销；
- **只截不外传**：截图默认只留在平台侧（产物 / 内存），不进日志明文。

包内分工：

- :mod:`windows`：桌面窗口枚举（谁在前台、窗口叫什么）；
- :mod:`capture`：截屏与 PNG 编码（不依赖任何图像库）；
- :mod:`input`：键鼠注入（``SendInput``）；
- :mod:`authorization`：授权模型（签发 / 校验 / 撤销 / 过期）；
- :mod:`vision`：视觉理解的结果契约（模型网关不在这一层）。

非 Windows 平台要**优雅降级**：所有对外入口抛 :class:`NotSupportedError`，
而不是让 ``ctypes`` 在 import 阶段就崩掉。
"""

from __future__ import annotations


class ComputerError(Exception):
    """电脑操作相关错误的基类。

    ``reason`` 是机器可读的原因码（跨语言稳定），``message`` 是给人看的说明。
    工具层会把它们翻译成 ``AppError``，所以这里不直接依赖 ``app.core.errors``
    ——服务层不应该知道 HTTP 的形状。
    """

    def __init__(self, message: str = "", *, reason: str = "computer_error") -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


class NotSupportedError(ComputerError):
    """当前平台不支持该能力（非 Windows，或缺少所需的 Win32 设施）。"""

    def __init__(self, message: str = "当前平台不支持电脑操作能力", *, reason: str = "not_supported") -> None:
        super().__init__(message, reason=reason)


class AuthorizationError(ComputerError):
    """授权不满足：缺失、已撤销、已过期、作用域不符或目标窗口不在范围内。"""

    def __init__(self, message: str = "缺少有效的电脑操作授权", *, reason: str = "authorization_failed") -> None:
        super().__init__(message, reason=reason)


__all__ = [
    "AuthorizationError",
    "ComputerError",
    "NotSupportedError",
]
