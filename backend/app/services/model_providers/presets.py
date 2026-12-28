"""模型提供商预设目录。

前端原来把 4 个供应商**硬编码**在
`frontend/src/features/organization/ModelProviders.tsx`（那份清单只有
name/base_url/models，不带能力与推理元数据），后端没有对应清单。
这里把它搬进后端，成为**单一事实源**：前端改成从
`GET /api/v1/models/presets` 读。

## 边界

- 预设是**只读的建议清单**：不含任何凭据，也不改变任何运行期行为；
- 预设里的 `kind` / `auth_style` 是**填表时的提示**，真正的生效值是
  目录库（`services/model_providers/local_catalog.py`）里存的那份；
- 上游类型（kind）的合法取值也在这里定义——**未知 kind 必须报错**，
  不能静默落 Mock（那会让「配错了上游」变成「模型不说话」）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.errors import AppError
from app.core.model_capabilities import ModelCapabilities
from app.services.model_providers.local_catalog import validate_endpoint

# 上游类型（kind）的合法取值。**这是唯一事实源**：注册表校验、网关建 provider
# 都以它为准。
PROVIDER_KINDS: tuple[str, ...] = ("openai_compatible", "ollama", "mock", "anthropic")

# 鉴权方式：决定请求头怎么拼（见 services/model_providers/model_connection.py）。
AUTH_STYLES: tuple[str, ...] = ("bearer", "x-api-key", "none")

# 上游协议：决定请求体/响应的形状。
PROTOCOLS: tuple[str, ...] = (
    "openai_chat_completions",
    "anthropic_messages",
    "ollama_chat",
)


@dataclass(frozen=True)
class ReasoningPreset:
    """这个预设支持哪些推理档位。

    `adapter` 对应 `core/model_capabilities.py` 里的适配器名；
    `modes` / `efforts` 是**档位形状**（不是上游承诺的具体取值）——
    真正的能力由目录库里配的那份决定。
    """

    adapter: str | None = None
    modes: tuple[str, ...] = ()
    efforts: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProviderPreset:
    """一个提供商的预设：地址、协议、鉴权方式、模型清单、默认能力。"""

    id: str
    name: str
    base_url: str
    kind: str
    protocol: str
    auth_style: str
    models: tuple[str, ...]
    capabilities: ModelCapabilities = field(default_factory=ModelCapabilities)
    reasoning: ReasoningPreset = field(default_factory=ReasoningPreset)

    def as_dict(self) -> dict[str, Any]:
        """对外形态（不含任何凭据）。"""
        return {
            "id": self.id,
            "name": self.name,
            "base_url": self.base_url,
            "kind": self.kind,
            "protocol": self.protocol,
            "auth_style": self.auth_style,
            "models": list(self.models),
            "capabilities": self.capabilities.model_dump(),
            "reasoning": {
                "adapter": self.reasoning.adapter,
                "modes": list(self.reasoning.modes),
                "efforts": list(self.reasoning.efforts),
            },
        }


# ---------------------------------------------------------------------------
# 预设清单
#
# 前四个来自前端原来的硬编码（`ModelProviders.tsx`），搬过来时**逐字保留**
# 地址与模型 id：改了会让已有用户的「一键填表」指向别的地方。
# ---------------------------------------------------------------------------

PROVIDER_PRESETS: tuple[ProviderPreset, ...] = (
    ProviderPreset(
        id="deepseek",
        name="DeepSeek",
        base_url="https://api.deepseek.com",
        kind="openai_compatible",
        protocol="openai_chat_completions",
        auth_style="bearer",
        models=("deepseek-v4-pro", "deepseek-flash"),
    ),
    ProviderPreset(
        id="minimax",
        name="MiniMax",
        base_url="https://api.minimax.io/v1",
        kind="openai_compatible",
        protocol="openai_chat_completions",
        auth_style="bearer",
        models=("MiniMax-M3.1-Flash",),
        # M3.1-Flash 默认按 max 思考；给 Agent 一个可调档位，避免单轮推理
        # 无限拉长。OpenAI 兼容端点接受 reasoning_effort。
        capabilities=ModelCapabilities(adapter="openai_reasoning_effort", mode="auto", effort="medium"),
        reasoning=ReasoningPreset(
            adapter="openai_reasoning_effort",
            modes=("auto", "enabled"),
            efforts=("low", "medium", "high", "xhigh", "max"),
        ),
    ),
    ProviderPreset(
        id="kimi",
        name="Kimi",
        base_url="https://api.moonshot.cn/v1",
        kind="openai_compatible",
        protocol="openai_chat_completions",
        auth_style="bearer",
        models=("kimi-k2.5",),
    ),
    ProviderPreset(
        id="qwen",
        name="Qwen",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        kind="openai_compatible",
        protocol="openai_chat_completions",
        auth_style="bearer",
        models=("qwen-plus",),
        reasoning=ReasoningPreset(
            adapter="dashscope",
            modes=("auto", "enabled", "disabled"),
            efforts=("1024", "8192"),
        ),
    ),
    ProviderPreset(
        id="anthropic",
        name="Anthropic",
        base_url="https://api.anthropic.com",
        kind="anthropic",
        protocol="anthropic_messages",
        auth_style="x-api-key",
        models=("claude-sonnet-4-5", "claude-haiku-4-5"),
        # 扩展思考**默认关闭**（opt-in）：budget_tokens 必须小于 max_tokens，
        # 默认打开反而会让「不配能力的用户」直接被上游拒。
        capabilities=ModelCapabilities(vision=True, adapter="anthropic_budget", mode="disabled"),
        reasoning=ReasoningPreset(
            adapter="anthropic_budget",
            modes=("auto", "enabled", "disabled"),
            efforts=("1024", "4096", "16384"),
        ),
    ),
    ProviderPreset(
        id="ollama",
        name="Ollama（本地）",
        base_url="http://127.0.0.1:11434",
        kind="ollama",
        protocol="ollama_chat",
        auth_style="none",
        models=("qwen2.5:7b",),
    ),
)


def is_known_kind(kind: str) -> bool:
    """这个上游类型有没有对应适配器。"""
    return kind in PROVIDER_KINDS


def _validate_presets(presets: tuple[ProviderPreset, ...]) -> None:
    """预设清单的完整性校验。

    **写错直接报错**（而不是等有人用到这个预设才发现）：清单是代码常量，
    里面有错就是 bug，不是运行时状况。
    """
    seen: set[str] = set()
    for preset in presets:
        if not preset.id or preset.id in seen:
            raise ValueError(f"预设 id 重复或为空：{preset.id!r}")
        seen.add(preset.id)
        if not preset.name:
            raise ValueError(f"预设 {preset.id} 缺少名称")
        try:
            validate_endpoint(preset.base_url)
        except AppError as exc:
            raise ValueError(f"预设 {preset.id} 的 base_url 不合法：{exc.message}") from exc
        if preset.kind not in PROVIDER_KINDS:
            raise ValueError(f"预设 {preset.id} 的 kind 不受支持：{preset.kind!r}")
        if preset.protocol not in PROTOCOLS:
            raise ValueError(f"预设 {preset.id} 的 protocol 不受支持：{preset.protocol!r}")
        if preset.auth_style not in AUTH_STYLES:
            raise ValueError(f"预设 {preset.id} 的 auth_style 不受支持：{preset.auth_style!r}")
        if not preset.models:
            raise ValueError(f"预设 {preset.id} 没有模型清单")


def load_provider_presets() -> tuple[ProviderPreset, ...]:
    """预设清单（只读）。"""
    _validate_presets(PROVIDER_PRESETS)
    return PROVIDER_PRESETS


def preset_by_id(preset_id: str) -> ProviderPreset | None:
    """按 id 找预设；找不到返回 None。"""
    for preset in load_provider_presets():
        if preset.id == preset_id:
            return preset
    return None


# 导入即校验：清单写错要在**启动时**暴露，而不是等某个页面调它。
_validate_presets(PROVIDER_PRESETS)
