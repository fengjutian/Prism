"""从挂载文件里读引导凭据（部署侧的 secret file）。

## 为什么需要这一层

「把口令写进环境变量」在容器与 Helm 里是最差的一种做法：环境变量会进
`docker inspect`、会被子进程继承、会出现在崩溃转储与 `ps e` 里。K8s Secret、
Docker secret、Compose 的 `secrets:` 的标准形态都是**挂一个文件**，应用自己读。

仓库里已经有一条「先审计后生效、默认关闭」的运行时配置通道，但引导口令不行：
它必须在**建号之前**就可用，早于任何租户、数据库或加密密钥。所以这里只做
最小的一件事——把「从哪里读口令」收敛成一个函数，供启动建号与状态端点共用。

## 约定（对齐 Docker 生态的 `*_FILE` 惯例）

- `BOOTSTRAP_ADMIN_PASSWORD_FILE` 指向一个文件，**文件内容就是口令**；
- 去掉末尾换行（`echo pw > f` 会留下一个 `\\n`），其余字符原样保留——
  口令里的空格、标点是口令的一部分，不能替用户「整理」；
- `BOOTSTRAP_ADMIN_PASSWORD` 与 `_FILE` **同时配置视为配置错误**：
  安静地二选一，运维会以为生效的是另一条；
- 文件读不到、不是 UTF-8、或去空白后为空 → **启动失败**。
  静默回落成「没配口令 = 不建号」会让一次部署看起来成功，实际进不去台。

## 为什么每次调用都重新解析，而不是缓存

与 `services/storage/registry.py` 同一个理由：测试会用 `monkeypatch.setattr`
改配置，缓存下来的值会让改动看起来「没生效」，那是最难查的一类 bug。
解析只发生在启动建号与一次状态查询上，成本可以忽略。
"""

from __future__ import annotations

from pathlib import Path

from app.core.config import settings

# 设置项名字：报错信息里要能直接指到「去改哪个环境变量」。
_PASSWORD_FILE_SETTING = "BOOTSTRAP_ADMIN_PASSWORD_FILE"
_PASSWORD_SETTING = "BOOTSTRAP_ADMIN_PASSWORD"


class BootstrapConfigError(RuntimeError):
    """引导配置不合格。

    刻意**不是** `AppError`：这不是一次 HTTP 请求的失败，而是进程启动前的
    配置错误。抛 `RuntimeError` 让 lifespan 直接失败，比返回一个 500 更诚实——
    一个读不到 secret 的实例本来就不该开始接流量。
    """


def read_secret_file(path: str | Path, *, setting_name: str) -> str:
    """读出 secret 文件的内容；末尾换行去掉，其余原样返回。"""
    target = Path(path).expanduser()
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise BootstrapConfigError(f"{setting_name} 指向的文件读不到：{target}（{reason}）") from exc
    except UnicodeDecodeError as exc:  # pragma: no cover - 依赖平台与文件内容
        raise BootstrapConfigError(f"{setting_name} 指向的文件不是 UTF-8 文本：{target}") from exc

    value = raw.rstrip("\r\n")
    if not value.strip():
        raise BootstrapConfigError(f"{setting_name} 指向的文件是空的：{target}")
    return value


def resolve_bootstrap_admin_password() -> str:
    """当前生效的引导管理员口令；没配置时返回空串。

    三条规则，顺序即优先级：

    1. 两个来源同时配置 → `BootstrapConfigError`（不猜）；
    2. 配了文件 → 读文件；
    3. 否则用环境变量（可能是空串，表示「不建号，走首启向导」）。
    """
    file_path = (settings.bootstrap_admin_password_file or "").strip()
    inline = settings.bootstrap_admin_password or ""
    if file_path and inline:
        raise BootstrapConfigError(
            f"{_PASSWORD_SETTING} 与 {_PASSWORD_FILE_SETTING} 只能配置一个："
            "同时配置时无法判断哪个才是运维的本意",
        )
    if file_path:
        return read_secret_file(file_path, setting_name=_PASSWORD_FILE_SETTING)
    return inline
