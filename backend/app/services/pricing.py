"""模型价格表与成本计算（V0.4 计费口径）。

**仓库里不写死价格。** 价格随供应商调整，写进代码的那一天就开始过期；
所以价格是一只「由运维注入的表」，格式固定、来源可换（环境变量 / 配置中心）。

金额用**整数微单位**（micros，1e-6 个币种单位）表示：

- 浮点累加会出现 `0.1 + 0.2 != 0.3` 这类问题，报表一求和就对不上；
- 整数在 SQLite / PostgreSQL 上的聚合行为一致；
- 1e-6 的粒度对「按 token 计费」已经足够（100 万 token 才 1 个币种单位）。

换算是纯整数运算：价格表单位是「每 100 万 token 的价格」，
`tokens × price_per_million` 恰好就是「微单位」——

    cost_micros = prompt_tokens * input_per_million + completion_tokens * output_per_million

因此中间过程不需要除以 1e6 再乘回来，也不会有精度损失。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.core.config import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelPrice:
    """某个模型的单价（每 100 万 token，单位同 `model_price_currency`）。"""

    input_per_million: Decimal
    output_per_million: Decimal

    def cost_micros(self, prompt_tokens: int, completion_tokens: int) -> int:
        """按 token 数算出金额（微单位，四舍五入到整数）。"""
        raw = (
            Decimal(max(0, prompt_tokens)) * self.input_per_million
            + Decimal(max(0, completion_tokens)) * self.output_per_million
        )
        return int(raw.quantize(Decimal("1")))


@dataclass(frozen=True)
class PriceTable:
    """一张价格表：模型名 → 单价，另有一个可选的兜底价。"""

    prices: dict[str, ModelPrice]
    default: ModelPrice | None
    currency: str

    def price_for(self, model: str | None) -> ModelPrice | None:
        if not model:
            return self.default
        # 先精确匹配；再按「去掉版本后缀的家族名」匹配一次，
        # 这样价格表里写 `gpt-4o` 也能覆盖 `gpt-4o-2024-08-06`。
        direct = self.prices.get(model)
        if direct is not None:
            return direct
        for name in sorted(self.prices, key=len, reverse=True):
            if model.startswith(f"{name}-") or model.startswith(f"{name}:"):
                return self.prices[name]
        return self.default

    def cost_micros(self, model: str | None, prompt_tokens: int, completion_tokens: int) -> int | None:
        """算不出价格时返回 None——「不知道」不能当成 0。"""
        price = self.price_for(model)
        if price is None:
            return None
        return price.cost_micros(prompt_tokens, completion_tokens)


EMPTY_TABLE = PriceTable(prices={}, default=None, currency="USD")

_MISSING = object()


def _price_from_json(raw: object) -> ModelPrice | None | object:
    """解析单个价格项；格式不对返回 `_MISSING`（区分「没有这一项」与「写错了」）。"""
    if not isinstance(raw, dict):
        return _MISSING
    try:
        return ModelPrice(
            input_per_million=Decimal(str(raw["input"])),
            output_per_million=Decimal(str(raw["output"])),
        )
    except (KeyError, InvalidOperation, TypeError):
        return _MISSING


def parse_price_table(raw: str, *, currency: str = "USD") -> PriceTable:
    """解析 JSON 价格表。

    解析失败**不抛异常**：价格表坏了应该让平台继续跑（金额显示为不可用），
    而不是让整个用量报表 500。错误会以 warning 记录，运维能在日志里看到。
    """
    if not raw or not raw.strip():
        return PriceTable(prices={}, default=None, currency=currency)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as err:
        logger.warning("MODEL_PRICES 不是合法 JSON，计费将不可用: %s", err)
        return PriceTable(prices={}, default=None, currency=currency)
    if not isinstance(payload, dict):
        logger.warning("MODEL_PRICES 必须是 JSON 对象，计费将不可用")
        return PriceTable(prices={}, default=None, currency=currency)

    prices: dict[str, ModelPrice] = {}
    default: ModelPrice | None = None
    for name, value in payload.items():
        price = _price_from_json(value)
        if price is _MISSING:
            logger.warning("MODEL_PRICES 里 %r 的价格格式不合法，已忽略", name)
            continue
        assert isinstance(price, ModelPrice)
        if name == "default":
            default = price
        else:
            prices[name] = price
    return PriceTable(prices=prices, default=default, currency=currency)


def current_price_table() -> PriceTable:
    """按当前配置构造价格表。

    每次调用都重新解析：配置在测试里会被 monkeypatch，缓存会让测试互相污染；
    一张几十项的 JSON 解析成本可以忽略。
    """
    return parse_price_table(settings.model_prices, currency=settings.model_price_currency)


def format_cost(micros: int | None, currency: str) -> str | None:
    """把微单位金额格式化成两位小数的字符串；`None` 表示「算不出来」。"""
    if micros is None:
        return None
    return f"{(Decimal(micros) / Decimal(1_000_000)).quantize(Decimal('0.01'))} {currency}"
