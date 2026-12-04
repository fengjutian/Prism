"""token 估算：上下文占用分解的 token 侧。

两件事必须钉住：

1. `estimate_input_tokens` 是**纯输入侧**口径（只看这次请求带进去的内容）；
2. `estimate_tokens` 仍然是「输入估算 + 输出上界」——它被网关与运行时用来做
   配额预留，改语义会动结算。
"""

import math

from app.core import runtime_config
from app.services.usage_reporting.quota import (
    CHARS_PER_TOKEN,
    estimate_input_tokens,
    estimate_tokens,
    estimate_tokens_from_chars,
)


# ---------------------------------------------------------------------------
# 纯输入侧估算
# ---------------------------------------------------------------------------


def test_empty_messages_cost_nothing():
    assert estimate_input_tokens([]) == 0
    assert estimate_input_tokens([{"role": "user", "content": ""}]) == 0


def test_missing_content_costs_nothing():
    """content 可能是 None（模型只发了工具调用）——那就不算字符。"""

    assert estimate_input_tokens([{"role": "assistant", "content": None}]) == 0
    assert estimate_input_tokens([{"role": "user"}]) == 0


def test_chinese_text_is_measured_by_characters():
    """中文按字符算——系数对中文偏乐观，所以这里只钉住「按字符」这件事。"""

    text = "你好，世界"
    assert estimate_input_tokens([{"role": "user", "content": text}]) == math.ceil(
        len(text) / CHARS_PER_TOKEN
    )


def test_code_text_is_measured_by_characters():
    code = "def f():\n    return 1\n"
    assert estimate_input_tokens([{"role": "user", "content": code}]) == math.ceil(
        len(code) / CHARS_PER_TOKEN
    )


def test_multimodal_content_list_only_counts_text_parts():
    """多模态消息的 content 是片段列表：只有 text 片段能按字符量。"""

    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "看这张图"},
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64," + "A" * 500},
                },
            ],
        }
    ]
    assert estimate_input_tokens(messages) == math.ceil(len("看这张图") / CHARS_PER_TOKEN)


def test_multimodal_parts_without_text_are_ignored():
    messages = [
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "x"}}]},
        {"role": "user", "content": ["不是字典的片段"]},
    ]
    assert estimate_input_tokens(messages) == 0


def test_all_messages_are_summed():
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "ok"},
    ]
    total_chars = sum(len(message["content"]) for message in messages)
    assert estimate_input_tokens(messages) == estimate_tokens_from_chars(total_chars)


# ---------------------------------------------------------------------------
# 字符 → token 的换算
# ---------------------------------------------------------------------------


def test_chars_to_tokens_uses_the_shared_ratio():
    assert estimate_tokens_from_chars(0) == 0
    assert estimate_tokens_from_chars(32) == 10
    assert estimate_tokens_from_chars(33) == 11  # 向上取整
    assert estimate_tokens_from_chars(-5) == 0  # 负数不当成 token


def test_input_estimate_matches_chars_estimate():
    messages = [{"role": "user", "content": "x" * 100}]
    assert estimate_input_tokens(messages) == estimate_tokens_from_chars(100)


# ---------------------------------------------------------------------------
# 与配额预留的关系（向后兼容）
# ---------------------------------------------------------------------------


def test_estimate_tokens_still_adds_the_output_upper_bound():
    """`estimate_tokens` 的语义不能动：它是准入门槛的上界估计。"""

    messages = [{"role": "user", "content": "你好"}]
    output_bound = runtime_config.get_setting("model_max_output_tokens")
    assert estimate_tokens(messages) == estimate_input_tokens(messages) + output_bound


def test_estimate_tokens_of_empty_messages_is_the_output_bound():
    output_bound = runtime_config.get_setting("model_max_output_tokens")
    assert estimate_tokens([]) == output_bound
