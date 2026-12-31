"""二进制读取守卫 + 图片工作区中间件。

覆盖三件事：

1. **判定本身**：魔数优先、NUL 兜底、扩展名只用来补充类别名；
2. **接入点**：二进制被 415 拦下（消息里不回显字节），文本的解码结果
   与加守卫之前逐字节一致；
3. **图片工作区**：只认登记过的产物、遵守数量与字节上限、超限就缩放，
   缩不进去就不放。
"""

from __future__ import annotations

import asyncio
import base64
import io
import random
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document
from PIL import Image

from app.core.config import settings
from app.core.errors import AppError
from app.core.model_capabilities import ModelCapabilities
from app.db.session import SessionLocal
from app.models.entities import ToolArtifact
from app.schemas.dto import MessageAttachment, MessageCreate
from app.services.agents.runtime.agent_runtime import AgentRuntime
from app.services.artifacts.workspace_image import (
    WorkspaceImage,
    collect_workspace_images,
    fit_image,
    to_image_url,
)
from app.services.conversations.chat_attachments import prepare_message_content
from app.services.knowledge_base import parsing
from app.services.storage.binary_guard import (
    assert_text_readable,
    describe_binary,
    detect_binary,
    image_media_type,
    is_image,
)
from app.services.tooling.core.gateway import ToolCallOutcome

# ---- 真二进制夹具：手工构造，不依赖任何外部文件 -----------------------------

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 8
PDF_BYTES = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + b"body" * 4
ZIP_BYTES = b"PK\x03\x04" + b"\x14\x00\x00\x00" + b"\x00" * 16
ELF_BYTES = b"\x7fELF\x02\x01\x01" + b"\x00" * 16
PE_BYTES = b"MZ\x90\x00" + b"\x00" * 16
GIF_BYTES = b"GIF89a" + b"\x00" * 12
NUL_BYTES = b"\x01\x02\x00\x03 garbage"

# 一张真实的 1×1 PNG（与 test_chat_attachments.py 用的是同一张）
PIXEL_PNG_BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aF9sAAAAASUVORK5CYII="
PIXEL_PNG_BYTES = base64.b64decode(PIXEL_PNG_BASE64)


def _legacy_decode(data: bytes) -> str:
    """加守卫之前的解码链——用来逐字节对照。"""
    for encoding in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _noise_png(width: int, height: int) -> bytes:
    """一张**不可压缩**的 PNG：噪声图，压不下去才好测上限。"""
    rng = random.Random(20261202)
    image = Image.new("RGB", (width, height))
    image.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(width * height)])
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _register_artifact(db, *, invocation_id: str, path: str, data: bytes) -> str:
    """登记一个产物，并把文件放到产物目录里。"""
    root = Path(settings.artifact_dir).expanduser().resolve() / "default" / invocation_id
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    artifact = ToolArtifact(
        tenant_id="default",
        invocation_id=invocation_id,
        run_id="run_workspace_image",
        tool_name="chart_renderer",
        path=path,
        size_bytes=len(data),
        sha256="0" * 64,
    )
    db.add(artifact)
    db.flush()
    return artifact.id


# ---------------------------------------------------------------------------
# 判定：魔数是主判据
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (PNG_BYTES, "image"),
        (GIF_BYTES, "image"),
        (PDF_BYTES, "pdf"),
        (ZIP_BYTES, "archive"),
        (ELF_BYTES, "executable"),
        (PE_BYTES, "executable"),
        (NUL_BYTES, "binary"),
    ],
)
def test_detects_real_binaries(data: bytes, kind: str):
    assert detect_binary(data) == kind


def test_nul_heuristic_catches_unknown_formats():
    """魔数表以外的格式靠 NUL 兜住。"""
    assert detect_binary(b"\x12\x34\x00\x56\x78") == "binary"
    # NUL 在 8 KiB 窗口之外就不算证据
    assert detect_binary(b"a" * 8192 + b"\x00") is None


def test_extension_cannot_disguise_a_binary():
    """伪装：PNG 字节叫 .txt——判据是字节，不是文件名。"""
    assert detect_binary(PNG_BYTES, "a.txt") == "image"
    assert detect_binary(PDF_BYTES, "a.txt") == "pdf"
    assert detect_binary(ZIP_BYTES, "a.txt") == "archive"


def test_extension_only_refines_the_category_name():
    """扩展名只补充类别名，不参与「是不是二进制」的判断。"""
    # docx/xlsx/pptx 都是 ZIP 打的包：类别要说准
    assert detect_binary(ZIP_BYTES, "report.docx") == "office"
    # 但没有图片魔数就不能因为后缀叫 .png 就说它是图片
    assert detect_binary(b"plain text", "chart.png") is None
    assert is_image(b"plain text", "chart.png") is False
    # 反过来：PNG 字节叫 .txt，仍然是图片
    assert is_image(PNG_BYTES, "a.txt") is True


@pytest.mark.parametrize(
    "data",
    [
        "预算管理的第一条原则是先冻结非必要支出。".encode(),
        "服务器部署在杭州".encode("gbk"),
        b"plain ascii text",
        b"",
        b"{}",
        b'{"a": 1}',
        b"\xef\xbb\xbfwith bom",
    ],
)
def test_real_text_is_not_flagged(data: bytes):
    assert detect_binary(data) is None


def test_image_media_type_only_for_images():
    assert image_media_type(PNG_BYTES) == "image/png"
    assert image_media_type(PDF_BYTES) is None


def test_describe_binary_is_human_readable():
    assert describe_binary("image") == "图片文件"
    assert describe_binary("unknown-kind")


# ---------------------------------------------------------------------------
# 接入点一：知识库解析
# ---------------------------------------------------------------------------


def test_parse_rejects_binary_named_as_text():
    with pytest.raises(AppError) as excinfo:
        parsing.extract_text("a.txt", PNG_BYTES)
    assert excinfo.value.status_code == 415
    assert "a.txt" in excinfo.value.message
    assert "PNG" in excinfo.value.message
    # 绝不回显字节内容
    assert "\x89" not in excinfo.value.message


def test_parse_rejects_binary_named_as_csv():
    with pytest.raises(AppError) as excinfo:
        parsing.extract_text("data.csv", ZIP_BYTES)
    assert excinfo.value.status_code == 415
    assert "PK\x03\x04" not in excinfo.value.message


@pytest.mark.parametrize(
    "data",
    [
        "预算管理的第一条原则是先冻结非必要支出。".encode(),
        "服务器部署在杭州".encode("gbk"),
        b"plain ascii text",
        b"{}",
    ],
)
def test_text_decoding_is_byte_for_byte_unchanged(data: bytes):
    """文本文件的解码结果与加守卫之前逐字节相同。"""
    assert parsing._decode(data, "a.txt") == _legacy_decode(data)
    assert parsing.extract_text("a.txt", data) == _legacy_decode(data).strip()


def test_html_text_decoding_is_unchanged():
    raw = "<html><body><p>机房在<strong>杭州</strong></p></body></html>".encode()
    # 去标签用空格替换（既有行为），这里只断言守卫没有改变它
    assert parsing.extract_text("page.html", raw) == "机房在 杭州"


def test_assert_text_readable_passes_for_text():
    assert assert_text_readable("纯文本".encode(), "a.txt") is None


# ---------------------------------------------------------------------------
# 接入点二：聊天附件
# ---------------------------------------------------------------------------


def _attachment(filename: str, data: bytes) -> MessageAttachment:
    return MessageAttachment(filename=filename, data_base64=base64.b64encode(data).decode("ascii"))


def test_chat_docx_uses_office_parser_and_retains_original():
    doc = Document()
    doc.add_paragraph("上线评审纪要")
    buffer = io.BytesIO()
    doc.save(buffer)
    data = buffer.getvalue()
    payload = MessageCreate(content="润色", attachments=[_attachment("review.docx", data)])
    prepared = asyncio.run(prepare_message_content(payload))
    assert "上线评审纪要" in prepared.content
    assert prepared.attachments[0].data == data
    disguised = MessageCreate(content="润色", attachments=[_attachment("review.txt", data)])
    with pytest.raises(AppError) as exc:
        asyncio.run(prepare_message_content(disguised))
    assert exc.value.status_code == 415


def test_chat_attachment_rejects_binary_named_as_text():
    payload = MessageCreate(content="看看这个", attachments=[_attachment("a.txt", PNG_BYTES)])
    with pytest.raises(AppError) as excinfo:
        asyncio.run(prepare_message_content(payload))
    assert excinfo.value.status_code == 415
    assert "a.txt" in excinfo.value.message
    assert "\x89" not in excinfo.value.message


def test_chat_attachment_text_is_unchanged():
    payload = MessageCreate(content="hi", attachments=[_attachment("notes.txt", "预算复核".encode())])
    prepared = asyncio.run(prepare_message_content(payload))
    assert prepared.content == "[Attachment: notes.txt]\n预算复核\n[/Attachment]\n\nhi"
    assert prepared.image_urls == ()


def test_chat_image_attachment_still_goes_to_vision_branch():
    """图片附件走视觉分支：不能被文本守卫误伤成 415。"""
    payload = MessageCreate(
        content="Describe this",
        attachments=[_attachment("pixel.png", PIXEL_PNG_BYTES)],
    )
    prepared = asyncio.run(prepare_message_content(payload))
    assert prepared.image_urls == (f"data:image/png;base64,{PIXEL_PNG_BASE64}",)
    assert "[Image: pixel.png]" in prepared.content


def test_chat_unsupported_binary_is_retained_only_when_originals_enabled(monkeypatch):
    monkeypatch.setattr(settings, "chat_attachment_keep_originals", True)
    payload = MessageCreate(
        content="",
        attachments=[_attachment("archive.bin", b"\x00\x01\x02binary")],
    )
    prepared = asyncio.run(prepare_message_content(payload))
    assert prepared.attachments[0].text == ""
    assert prepared.attachments[0].content_type == "application/octet-stream"
    assert "Binary attachment; original retained" in prepared.content

    monkeypatch.setattr(settings, "chat_attachment_keep_originals", False)
    with pytest.raises(AppError) as excinfo:
        asyncio.run(prepare_message_content(payload))
    assert excinfo.value.status_code == 415


def test_chat_image_with_wrong_magic_is_still_415():
    """格式与扩展名不符仍然是 415（既有语义不变）。"""
    payload = MessageCreate(content="", attachments=[_attachment("image.png", b"image")])
    with pytest.raises(AppError) as excinfo:
        asyncio.run(prepare_message_content(payload))
    assert excinfo.value.status_code == 415


# ---------------------------------------------------------------------------
# 图片工作区中间件
# ---------------------------------------------------------------------------


def test_collect_workspace_images_picks_only_registered_images():
    with SessionLocal() as db:
        png_id = _register_artifact(db, invocation_id="inv_ws_pick", path="chart.png", data=PIXEL_PNG_BYTES)
        _register_artifact(db, invocation_id="inv_ws_pick", path="notes.txt", data=b"hello")
        images = collect_workspace_images(db, [png_id])

    assert [image.path for image in images] == ["chart.png"]
    assert images[0].media_type == "image/png"
    assert images[0].data == PIXEL_PNG_BYTES
    assert (images[0].width, images[0].height) == (1, 1)


def test_collect_workspace_images_skips_unknown_artifact():
    with SessionLocal() as db:
        assert collect_workspace_images(db, ["not-a-real-id"]) == []


def test_collect_workspace_images_respects_count_limit():
    with SessionLocal() as db:
        ids = [
            _register_artifact(db, invocation_id="inv_ws_count", path=f"chart{index}.png", data=PIXEL_PNG_BYTES)
            for index in range(3)
        ]
        images = collect_workspace_images(db, ids, max_count=2)
    assert len(images) == 2


def test_collect_workspace_images_respects_byte_limit():
    """超字节上限的图先缩放；缩进上限就放，缩不进去就不放。"""
    big = _noise_png(400, 400)
    with SessionLocal() as db:
        artifact_id = _register_artifact(db, invocation_id="inv_ws_bytes", path="big.png", data=big)
        images = collect_workspace_images(db, [artifact_id], max_bytes=4096, max_edge=64)
    assert len(images) == 1
    assert len(images[0].data) <= 4096
    assert len(images[0].data) < len(big)


def test_collect_workspace_images_drops_image_that_cannot_fit():
    """缩到最小也压不进上限：宁可不放，也不要把模型撑爆。"""
    big = _noise_png(400, 400)
    with SessionLocal() as db:
        artifact_id = _register_artifact(db, invocation_id="inv_ws_drop", path="big.png", data=big)
        images = collect_workspace_images(db, [artifact_id], max_bytes=16, max_edge=64)
    assert images == []


def test_collect_workspace_images_disabled_by_setting(monkeypatch):
    monkeypatch.setattr(settings, "workspace_image_enabled", False)
    with SessionLocal() as db:
        artifact_id = _register_artifact(db, invocation_id="inv_ws_off", path="chart.png", data=PIXEL_PNG_BYTES)
        assert collect_workspace_images(db, [artifact_id]) == []


def test_fit_image_returns_original_when_under_limit():
    assert fit_image(PIXEL_PNG_BYTES, max_bytes=1024 * 1024, max_edge=1568) == PIXEL_PNG_BYTES


def test_fit_image_scales_down_to_fit():
    big = _noise_png(400, 400)
    assert len(big) > 8192
    fitted = fit_image(big, max_bytes=8192, max_edge=64)
    assert fitted is not None
    assert len(fitted) <= 8192
    with Image.open(io.BytesIO(fitted)) as image:
        width, height = image.size
    assert max(width, height) < 400


def test_fit_image_returns_none_when_it_cannot_fit():
    big = _noise_png(400, 400)
    assert fit_image(big, max_bytes=16, max_edge=64) is None


def test_to_image_url_builds_data_url():
    image = WorkspaceImage(path="chart.png", data=PIXEL_PNG_BYTES, media_type="image/png")
    url = to_image_url(image)
    assert url.startswith("data:image/png;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == PIXEL_PNG_BYTES


# ---------------------------------------------------------------------------
# 运行时接入：工具产出的图片回灌给模型
# ---------------------------------------------------------------------------


class _StubRecorder:
    """只记录事件——回灌的图片不该进事件负载。"""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, event_type: str, **payload) -> None:
        self.events.append((event_type, payload))


def _state(model: str):
    return SimpleNamespace(
        agent=SimpleNamespace(model=model),
        messages=[{"role": "user", "content": "画个图"}],
        recorder=_StubRecorder(),
    )


def _outcome(artifact_id: str) -> ToolCallOutcome:
    return ToolCallOutcome(
        invocation_id="inv_ws_runtime",
        tool_name="chart_renderer",
        status="succeeded",
        allowed=True,
        reason="",
        result={"artifacts": [{"path": "chart.png", "artifact_id": artifact_id}]},
    )


def test_runtime_feeds_workspace_images_to_the_next_request(monkeypatch):
    monkeypatch.setattr(settings, "model_provider", "openai_compatible")
    monkeypatch.setattr(settings, "model_api_key", "test-key")
    monkeypatch.setattr(settings, "model_capabilities", {"gpt-4o-mini": ModelCapabilities(vision=True)})
    with SessionLocal() as db:
        artifact_id = _register_artifact(
            db, invocation_id="inv_ws_runtime", path="chart.png", data=PIXEL_PNG_BYTES
        )
        state = _state("gpt-4o-mini")
        asyncio.run(AgentRuntime()._attach_workspace_images(db, state, [_outcome(artifact_id)], iteration=1))

    assert len(state.messages) == 2
    assert state.messages[-1]["role"] == "user"
    assert "chart.png" in state.messages[-1]["content"]
    assert state.messages[-1]["image_urls"] == [f"data:image/png;base64,{PIXEL_PNG_BASE64}"]
    # 事件里只有路径与张数，没有字节
    assert state.recorder.events[0][0] == "workspace.image.attached"
    assert "image_urls" not in state.recorder.events[0][1]


def test_runtime_skips_workspace_images_for_text_only_models():
    """视觉模型不可用时跳过图片，但**留下结构化信号**：不报错、不中断运行。"""
    with SessionLocal() as db:
        artifact_id = _register_artifact(
            db, invocation_id="inv_ws_text_only", path="chart.png", data=PIXEL_PNG_BYTES
        )
        state = _state("gpt-4o-mini")
        asyncio.run(AgentRuntime()._attach_workspace_images(db, state, [_outcome(artifact_id)], iteration=1))

    # 跳过不是无声的：事件里带原因与张数，不带路径
    assert state.recorder.events[0][0] == "workspace.image.skipped"
    assert state.recorder.events[0][1]["reason"] == "vision_unavailable"
    assert state.recorder.events[0][1]["count"] == 1
    assert "path" not in state.recorder.events[0][1]

    # 对模型也要说清楚"有图但没送到"：否则它会以为工作区里没图，
    # 然后在交付说明里声称"已逐页核对版面"。
    assert len(state.messages) == 2
    note = state.messages[-1]
    assert note["role"] == "user"
    assert "1 张图片" in note["content"]
    assert "未做目视核对" in note["content"]
    assert "image_urls" not in note


def test_runtime_ignores_tool_results_without_artifacts():
    with SessionLocal() as db:
        state = _state("gpt-4o-mini")
        outcome = ToolCallOutcome(
            invocation_id="inv_ws_none",
            tool_name="echo",
            status="succeeded",
            allowed=True,
            reason="",
            result={"text": "hi"},
        )
        asyncio.run(AgentRuntime()._attach_workspace_images(db, state, [outcome], iteration=1))

    assert len(state.messages) == 1
