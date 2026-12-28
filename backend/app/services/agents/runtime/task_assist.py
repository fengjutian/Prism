"""Bounded model recovery and task guidance. Never retry a tool invocation."""

import asyncio
import re
from dataclasses import replace

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.model_providers.model_gateway import StreamDone, TextDelta
from app.services.model_providers.provider_errors import RetryWait


def steps(text):
    parts = re.split(r"(?:\n\s*(?:[-*]|\d+[、.)])\s*|[；;]|[，,。]\s*(?:然后|再|最后)|\bthen\b)", text, flags=re.I)
    return [s.strip()[:160] for s in parts if s.strip()][:12]


def criteria_count(text):
    _, marker, tail = text.rpartition("验收标准（逐项验证并提供依据）\n")
    return min(20, sum(line.startswith("- ") for line in tail.splitlines())) if marker else 0


def assess_criteria(text, total):
    rows = {}
    for number, status, evidence in re.findall(
        r"(?m)^\s*验收\s*(\d{1,2})[：:]\s*(通过|未通过|待确认)[，,、：: \t]+([^\n]+)", text
    ):
        index = int(number)
        if 1 <= index <= total and evidence.strip():
            rows[index] = status
    return {"total": total, "reported": len(rows), "passed": sum(s == "通过" for s in rows.values())}


def guide_task(messages, names, state, work, turn):
    tasks = steps(state.user_message.content)
    hints = []
    if criteria_count(state.user_message.content):
        hints.append(
            "按用户验收标准顺序，结尾逐项单独一行写‘验收1：通过，具体依据’。状态限通过、未通过、待确认。没有证据用待确认，勿重复已执行的写入。"
        )
    if len(tasks) > 1:
        hints.append(
            "用户请求包含多个步骤。按依赖关系拆解、逐项执行并依据结果验收。仅在有证据时标记完成，最后说明未完成项。"
        )
        if "write_todos" in names:
            hints.append("先用 write_todos 建立任务清单，关键步骤完成后更新状态。")
    if work.failed_checks:
        hints.append("根据检查失败的具体原因做最小必要修复，再运行原检查。不得扩大授权或重复已成功的写操作。")
    if work.blocked:
        hints.append("已检测到重复失败。停止相同尝试，改用安全的不同方法，无法继续时明确报告阻塞。")
    if hints and messages and messages[0].get("role") == "system":
        messages = [{**messages[0], "content": messages[0]["content"] + "\n" + "\n".join(hints)}, *messages[1:]]
    return messages


async def _bounded_events(events, deadline):
    iterator = aiter(events)
    try:
        while True:
            timer = asyncio.timeout_at(deadline)
            try:
                async with timer:
                    event = await anext(iterator)
            except StopAsyncIteration:
                return
            except TimeoutError as exc:
                if not timer.expired():
                    raise
                raise AppError(
                    ErrorCode.MODEL_TIMEOUT,
                    "模型请求超出总截止时间",
                    status_code=504,
                    details={"turn_budget_exhausted": True},
                ) from exc
            yield event
    finally:
        if close := getattr(iterator, "aclose", None):
            await close()


def turn_deadline_seconds() -> float:
    return max(1.0, settings.model_request_deadline_seconds or runtime_config.get_setting("model_timeout_seconds"))


async def retry_stream(factory, recorder, turn, *, resume=None, overflow=None, extend=None, notify_retry=False):
    deadline = asyncio.get_running_loop().time() + turn_deadline_seconds()
    retried = False
    for attempt in range(2):
        started = False
        received = False
        parts = []
        finished = False
        try:
            async for event in _bounded_events(factory(), deadline):
                if isinstance(event, RetryWait):
                    retried = True
                    yield event
                    continue
                received = True
                if isinstance(event, TextDelta):
                    parts.append(event.text)
                    started = started or bool(event.text.strip())
                if isinstance(event, StreamDone):
                    reply = event.reply
                    if not reply.tool_calls and not reply.text.strip():
                        if started:
                            event = StreamDone(reply=replace(reply, text="".join(parts)))
                        else:
                            raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "模型返回空内容", status_code=502)
                    finished = True
                    if extend and not reply.tool_calls and reply.finish_reason == "length" and reply.text.strip():
                        recorder.event("model.truncated", iteration=turn)
                        async for continuation in _bounded_events(extend(reply.text), deadline):
                            if not isinstance(continuation, StreamDone):
                                continue
                            tail = continuation.reply
                            suffix = tail.text.removeprefix(reply.text)
                            if tail.tool_calls or not suffix.strip():
                                break
                            yield TextDelta(text=suffix)
                            event = StreamDone(
                                reply=replace(
                                    tail,
                                    text=reply.text + suffix,
                                    prompt_tokens=combined(reply.prompt_tokens, tail.prompt_tokens),
                                    completion_tokens=combined(reply.completion_tokens, tail.completion_tokens),
                                )
                            )
                            recorder.event("model.extended", iteration=turn, chars=len(suffix))
                            break
                        if event.reply.finish_reason == "length":
                            warning = "\n\n[输出仍受长度限制，请继续。]"
                            yield TextDelta(text=warning)
                            event = StreamDone(reply=replace(event.reply, text=event.reply.text + warning))
                yield event
            if started and not finished:
                # A clean socket EOF is not a completed model response.
                raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "模型输出流提前结束", status_code=502)
            if not received or (parts and not finished and not started):
                raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "模型未返回内容", status_code=502)
            return
        except (TimeoutError, ConnectionError, AppError) as exc:
            if finished or attempt or retried or asyncio.get_running_loop().time() >= deadline:
                raise
            details = (exc.details or {}) if isinstance(exc, AppError) else {}
            kind = details.get("provider_kind")
            if kind == "quota":
                raise
            if kind == "rate_limit" or details.get("provider_status") == 429:
                if started:
                    raise
                recorder.event("model.rate_limit", iteration=turn, seconds=5)
                if notify_retry:
                    yield RetryWait.after(kind or "rate_limit", 5)
                await asyncio.sleep(5)
                continue
            if (
                not started
                and overflow
                and isinstance(exc, AppError)
                and (exc.details or {}).get("context_overflow")
            ):
                if overflow():
                    continue
                raise
            if (
                isinstance(exc, AppError)
                and isinstance(exc.details, dict)
                and exc.details.get("first_response_timeout")
            ):
                # The gateway has already retried or switched providers.
                raise
            if isinstance(exc, AppError) and not (
                exc.code == ErrorCode.MODEL_TIMEOUT
                or (exc.code == ErrorCode.MODEL_PROVIDER_ERROR and exc.status_code in (502, 503, 504))
            ):
                raise
            if started:
                prefix = "".join(parts)
                if not resume or not prefix.strip():
                    raise
                recorder.event("model.continue", iteration=turn, saved_chars=len(prefix))
                # Keep the original draft intact if the continuation fails too.
                async for event in _bounded_events(resume(prefix), deadline):
                    if not isinstance(event, StreamDone):
                        continue
                    if event.reply.tool_calls:
                        raise exc
                    suffix = event.reply.text.removeprefix(prefix)
                    if not suffix.strip():
                        raise exc
                    yield TextDelta(text=suffix)
                    yield StreamDone(reply=replace(event.reply, text=prefix + suffix))
                    return
                raise
            reason = (
                "timeout"
                if isinstance(exc, TimeoutError)
                or (isinstance(exc, AppError) and (exc.code == ErrorCode.MODEL_TIMEOUT or exc.status_code == 504))
                else kind or "connection"
            )
            recorder.event("model.retry", iteration=turn, attempt=2, reason=reason)
            if notify_retry:
                yield RetryWait.after(reason, 0.35)
            await asyncio.sleep(0.35)


def combined(first, second):
    return first + second if first is not None and second is not None else None


def compact_history(messages):
    # Preserve earlier user constraints as quoted history, never elevate them to system instructions.
    users = [m for m in messages if m.get("role") == "user"]
    if len(users) < 4:
        return messages, 0
    saved = 0
    result = []
    recent = False
    for m in messages:
        if m is users[-2]:
            recent = True
        text = m.get("content")
        if (
            not recent
            and m.get("role") in ("user", "assistant")
            and not m.get("tool_calls")
            and m is not users[-1]
            and m is not users[-2]
            and isinstance(text, str)
            and len(text) > 1200
            and not m.get("image_urls")
        ):
            key = []
            for group, pattern in enumerate(
                (
                    r"必须|禁止|不要|要求|验收|must|never|avoid",
                    r"决定|结论|decision|失败|错误|failed|error",
                    r"证据|产物|artifact|evidence|sha256|run_id",
                )
            ):
                limit = len(key) + (4 if group == 0 else 1)
                matches = re.finditer(pattern, text, re.I)
                for match in matches:
                    excerpt = text[max(0, match.start() - 25) : match.end() + 75].strip()
                    if excerpt not in key:
                        key.append(excerpt)
                        if len(key) >= limit:
                            break
            brief = text[:240] + "\n[历史节选，部分内容已省略]\n" + "\n".join(key) + "\n" + text[-200:]
            saved += len(text) - len(brief)
            m = {**m, "content": brief}
        result.append(m)
    return result, saved
