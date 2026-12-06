"""P4 token 估算：默认字符口径不变，tiktoken 可插拔。"""

from __future__ import annotations

from app.core.config import settings
from app.services.usage_reporting import tokenizer


def test_chars_mode_matches_old_formula(monkeypatch):
    monkeypatch.setattr(settings, "gateway_tokenizer", "chars", raising=False)
    messages = [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "你好"}]
    assert tokenizer.count_messages(messages) == 3  # ceil(7 / 3.2)


def test_tiktoken_mode_uses_encoder(monkeypatch):
    class FakeEncoding:
        def encode(self, text: str) -> list[int]:
            return list(range(len(text)))

    monkeypatch.setattr(settings, "gateway_tokenizer", "tiktoken", raising=False)
    monkeypatch.setattr(tokenizer, "_encoding", lambda: FakeEncoding())
    messages = [{"role": "user", "content": "abcd"}]
    assert tokenizer.count_messages(messages) == 4 + 4 + 3


def test_tiktoken_missing_falls_back_to_chars(monkeypatch):
    monkeypatch.setattr(settings, "gateway_tokenizer", "tiktoken", raising=False)
    monkeypatch.setattr(tokenizer, "_encoding", lambda: None)
    assert tokenizer.count_text("abcd") == 2
