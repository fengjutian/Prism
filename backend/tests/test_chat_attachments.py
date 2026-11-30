"""聊天附件：上传 → 引用 → 注入上下文 → 挂到消息上。

覆盖三条主线：
1. 上传：能存、类型对、大小有闸、解析失败要有明确错误；
2. 注入：附件正文真的进了模型看到的那条 user 消息，且不破坏普通消息；
3. 边界：跨会话 / 跨租户引用一律 404，不静默丢弃；超长附件要截断且**明说**截断了。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core.config import settings
from app.services.attachments import (
    ATTACHMENT_HEADER,
    ATTACHMENT_TRUNCATED,
    MAX_ATTACHMENTS_PER_MESSAGE,
    build_attachment_block,
)


def _h(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def _upload(client, conversation_id: str, filename: str, data: bytes, content_type="text/plain", headers=None):
    return client.post(
        f"/api/v1/conversations/{conversation_id}/attachments",
        files={"file": (filename, data, content_type)},
        headers=headers,
    )


def _upload_text(client, conversation_id: str, filename: str, text: str, headers=None) -> dict:
    response = _upload(client, conversation_id, filename, text.encode("utf-8"), headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 上传
# ---------------------------------------------------------------------------


def test_upload_attachment_returns_metadata(client, conversation):
    body = _upload_text(client, conversation["id"], "notes.txt", "第一行\n第二行")

    assert body["filename"] == "notes.txt"
    assert body["chars"] == len("第一行\n第二行")
    assert body["bytes"] == len("第一行\n第二行".encode())
    assert body["conversation_id"] == conversation["id"]
    # 上传时还没被任何消息引用
    assert body["message_id"] is None


def test_upload_attachment_to_missing_conversation_returns_404(client):
    response = _upload(client, "nope", "a.txt", b"hi")
    assert response.status_code == 404


def test_upload_unsupported_type_returns_415(client, conversation):
    response = _upload(client, conversation["id"], "tool.exe", b"MZ...")
    assert response.status_code == 415


def test_upload_legacy_office_type_tells_you_what_to_save_as(client, conversation):
    response = _upload(client, conversation["id"], "old.doc", b"\xd0\xcf\x11\xe0")
    assert response.status_code == 415
    detail = response.json()["error"]["message"]
    assert ".docx" in detail


def test_upload_oversize_file_returns_413(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "attachment_max_upload_bytes", 16)
    response = _upload(client, conversation["id"], "big.txt", b"x" * 1024)
    assert response.status_code == 413


def test_upload_empty_file_returns_error(client, conversation):
    """空文件解析不出东西，不该给出一个空附件让人以为传成功了。"""
    response = _upload(client, conversation["id"], "empty.txt", b"")
    assert response.status_code in (400, 415, 422)


# ---------------------------------------------------------------------------
# 注入
# ---------------------------------------------------------------------------


def test_send_message_injects_attachment_before_user_text(client, conversation):
    attachment = _upload_text(client, conversation["id"], "report.txt", "季度营收 120 万")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "总结一下", "attachment_ids": [attachment["id"]]},
    )
    assert response.status_code == 200, response.text

    content = response.json()["user_message"]["content"]
    assert content == "[附件: report.txt]\n季度营收 120 万\n\n总结一下"
    # 附件在前、提问在后
    assert content.index("[附件:") < content.index("总结一下")


def test_model_actually_sees_attachment_text(client, conversation):
    """注入不是只写进 DB——模型看到的那条消息里也得有。"""
    attachment = _upload_text(client, conversation["id"], "report.txt", "季度营收 120 万")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "总结一下", "attachment_ids": [attachment["id"]]},
    )
    # mock provider 会回显最后一条 user 消息
    assert "季度营收 120 万" in response.json()["assistant_message"]["content"]


def test_send_message_without_attachments_keeps_content_untouched(client, conversation):
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "纯文本"}
    )
    assert response.json()["user_message"]["content"] == "纯文本"


def test_attachment_stays_in_history_for_next_turn(client, conversation):
    """附件必须留在会话历史里，否则下一轮问「第三行是多少」模型就看不到。"""
    attachment = _upload_text(client, conversation["id"], "table.txt", "行1\n行2\n行3")
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "看表", "attachment_ids": [attachment["id"]]},
    )
    client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "第三行？"})

    page = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    first_user = [m for m in page["items"] if m["role"] == "user"][0]
    assert "行3" in first_user["content"]


def test_stream_message_injects_attachment(client, conversation):
    attachment = _upload_text(client, conversation["id"], "s.txt", "流式附件正文")

    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        json={"content": "看看", "attachment_ids": [attachment["id"]]},
    ) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())

    assert "completed" in body
    assert "流式附件正文" in body


def test_two_attachments_are_in_requested_order(client, conversation):
    first = _upload_text(client, conversation["id"], "a.txt", "AAA")
    second = _upload_text(client, conversation["id"], "b.txt", "BBB")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "q", "attachment_ids": [second["id"], first["id"]]},
    )
    content = response.json()["user_message"]["content"]
    assert content.index("BBB") < content.index("AAA")


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------


def test_unknown_attachment_id_returns_404(client, conversation):
    """找不到就报错，不静默丢弃——「文件传了但没生效」必须是能查到的错误。"""
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "hi", "attachment_ids": ["no-such-id"]},
    )
    assert response.status_code == 404


def test_attachment_from_another_conversation_returns_404(client, conversation, agent):
    other = client.post(
        f"/api/v1/agents/{agent['id']}/conversations", json={"title": "另一个会话"}
    ).json()
    attachment = _upload_text(client, other["id"], "x.txt", "别的会话的附件")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "hi", "attachment_ids": [attachment["id"]]},
    )
    assert response.status_code == 404


def test_attachment_ids_over_limit_returns_422(client, conversation):
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "hi", "attachment_ids": [f"a{i}" for i in range(MAX_ATTACHMENTS_PER_MESSAGE + 1)]},
    )
    assert response.status_code == 422


def test_attachment_is_linked_to_the_message(client, conversation):
    attachment = _upload_text(client, conversation["id"], "linked.txt", "内容")
    sent = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "hi", "attachment_ids": [attachment["id"]]},
    ).json()

    page = client.get(f"/api/v1/conversations/{conversation['id']}/attachments").json()
    assert page["total"] == 1
    assert page["items"][0]["message_id"] == sent["user_message"]["id"]


def test_list_attachments_is_empty_for_conversation_without_any(client, conversation):
    page = client.get(f"/api/v1/conversations/{conversation['id']}/attachments").json()
    assert page["total"] == 0
    assert page["items"] == []


def test_attachments_are_tenant_isolated(client, tenant_key):
    key_a, key_b = tenant_key("tenant-a"), tenant_key("tenant-b")

    # 会话建在 tenant-a 名下
    agent_a = client.post("/api/v1/agents", json={"name": "a"}, headers=_h(key_a)).json()
    conv_a = client.post(
        f"/api/v1/agents/{agent_a['id']}/conversations", json={"title": "a"}, headers=_h(key_a)
    ).json()
    attachment = _upload_text(client, conv_a["id"], "secret.txt", "机密内容", headers=_h(key_a))
    attachment_id = attachment["id"]

    # B 用自己的密钥看不到 A 的会话，也就看不到 A 的附件
    assert (
        client.get(
            f"/api/v1/conversations/{conv_a['id']}/attachments", headers=_h(key_b)
        ).status_code
        == 404
    )
    # B 也不能引用 A 的附件 id
    agent_b = client.post("/api/v1/agents", json={"name": "b"}, headers=_h(key_b)).json()
    conv_b = client.post(
        f"/api/v1/agents/{agent_b['id']}/conversations", json={"title": "b"}, headers=_h(key_b)
    ).json()
    response = client.post(
        f"/api/v1/conversations/{conv_b['id']}/messages",
        json={"content": "hi", "attachment_ids": [attachment_id]},
        headers=_h(key_b),
    )
    assert response.status_code == 404

    # A 自己看得到自己的附件（隔离不能靠"谁都看不到"蒙混过关）
    own = client.get(f"/api/v1/conversations/{conv_a['id']}/attachments", headers=_h(key_a))
    assert own.status_code == 200
    assert own.json()["total"] == 1


def test_oversize_attachment_text_is_truncated_and_says_so(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "attachment_max_chars", 200)
    attachment = _upload_text(client, conversation["id"], "long.txt", "长" * 5000)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "q", "attachment_ids": [attachment["id"]]},
    )
    content = response.json()["user_message"]["content"]
    assert ATTACHMENT_TRUNCATED in content
    # 截断必须让模型知道自己看到的不完整
    assert len(content) <= 200 + len("q") + 2


def test_attachment_text_is_not_truncated_when_it_fits(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "attachment_max_chars", 12000)
    attachment = _upload_text(client, conversation["id"], "small.txt", "短文本")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "q", "attachment_ids": [attachment["id"]]},
    )
    content = response.json()["user_message"]["content"]
    assert ATTACHMENT_TRUNCATED not in content
    assert "短文本" in content


def test_attachment_cannot_be_reused_in_another_message(client, conversation):
    """一个附件只属于一条消息。

    复用的话，「附件卡片」挂在旧消息上、附件正文却出现在新消息里——
    两边对不上。要再用一次，重新上传。
    """
    attachment = _upload_text(client, conversation["id"], "once.txt", "只该用一次")
    first = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "一", "attachment_ids": [attachment["id"]]},
    )
    assert first.status_code == 200

    second = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "二", "attachment_ids": [attachment["id"]]},
    )
    assert second.status_code == 422
    assert "已被其它消息使用" in second.json()["error"]["message"]


def test_unused_attachment_can_be_deleted(client, conversation):
    attachment = _upload_text(client, conversation["id"], "wrong.txt", "传错了")

    response = client.delete(
        f"/api/v1/conversations/{conversation['id']}/attachments/{attachment['id']}"
    )
    assert response.status_code == 204, response.text
    page = client.get(f"/api/v1/conversations/{conversation['id']}/attachments").json()
    assert page["total"] == 0


def test_referenced_attachment_cannot_be_deleted(client, conversation):
    """已被引用的删不得：那条消息的正文里已经有附件内容了。"""
    attachment = _upload_text(client, conversation["id"], "used.txt", "用过了")
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "hi", "attachment_ids": [attachment["id"]]},
    )

    response = client.delete(
        f"/api/v1/conversations/{conversation['id']}/attachments/{attachment['id']}"
    )
    assert response.status_code == 409
    page = client.get(f"/api/v1/conversations/{conversation['id']}/attachments").json()
    assert page["total"] == 1


def test_delete_unknown_attachment_returns_404(client, conversation):
    response = client.delete(
        f"/api/v1/conversations/{conversation['id']}/attachments/no-such-id"
    )
    assert response.status_code == 404


def test_delete_attachment_of_another_conversation_returns_404(client, conversation, agent):
    other = client.post(
        f"/api/v1/agents/{agent['id']}/conversations", json={"title": "另一个会话"}
    ).json()
    attachment = _upload_text(client, other["id"], "x.txt", "别的会话的")

    response = client.delete(
        f"/api/v1/conversations/{conversation['id']}/attachments/{attachment['id']}"
    )
    assert response.status_code == 404
    # 别的会话里那个还在
    still = client.get(f"/api/v1/conversations/{other['id']}/attachments").json()
    assert still["total"] == 1


# ---------------------------------------------------------------------------
# 纯函数层
# ---------------------------------------------------------------------------


class _FakeAttachment:
    def __init__(self, filename: str, text: str):
        self.filename = filename
        self.text = text


def test_build_block_respects_max_chars():
    block = build_attachment_block(
        [_FakeAttachment("a.txt", "x" * 100)], max_chars=50
    )
    assert len(block) <= 50
    assert ATTACHMENT_TRUNCATED in block


def test_build_block_keeps_whole_attachment_when_it_fits():
    block = build_attachment_block(
        [_FakeAttachment("a.txt", "短"), _FakeAttachment("b.txt", "也短")], max_chars=1000
    )
    assert block == "[附件: a.txt]\n短\n\n[附件: b.txt]\n也短"


def test_build_block_stops_at_first_truncation():
    """不逐段均分：均分出来每段都残缺，模型拿到的是一堆碎纸。"""
    block = build_attachment_block(
        [_FakeAttachment("a.txt", "x" * 100), _FakeAttachment("b.txt", "y" * 100)],
        max_chars=80,
    )
    assert "[附件: b.txt]" not in block
    assert ATTACHMENT_TRUNCATED in block


def test_build_block_returns_empty_for_no_attachments():
    assert build_attachment_block([], max_chars=1000) == ""


def test_build_block_returns_empty_when_budget_is_zero():
    assert build_attachment_block([_FakeAttachment("a.txt", "x")], max_chars=0) == ""


# ---------------------------------------------------------------------------
# 前后端契约
# ---------------------------------------------------------------------------


def _frontend_pattern() -> re.Pattern[str]:
    """从前端源码里把正则抠出来，用 Python 编译一遍。

    抄一份正则过来是不行的——抄的那份会跟前端一起漂，漂了也测不出来。
    """
    source = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "types.ts").read_text(
        encoding="utf-8"
    )
    found = re.search(r"ATTACHMENT_BLOCK_RE\s*=\s*/(.+?)/[a-z]*;", source)
    assert found, "前端没有导出 ATTACHMENT_BLOCK_RE"
    raw = found.group(1)
    # JS 里没有 m 修饰的 $ 等价于 Python 的 \Z（Python 的 $ 还会匹配末尾换行前）
    if raw.endswith("$"):
        raw = raw[:-1] + r"\Z"
    return re.compile(raw)


@pytest.mark.parametrize(
    "filename",
    ["report.docx", "表格 2024.xlsx", "a-b_c.txt", "名字.文档", "UPPER.TXT"],
    ids=["ascii", "chinese", "dash", "dots", "upper"],
)
def test_backend_header_is_recognized_by_frontend_pattern(filename):
    pattern = _frontend_pattern()
    header = ATTACHMENT_HEADER.format(filename=filename)
    assert pattern.match(header), header


def test_frontend_pattern_does_not_match_plain_text():
    pattern = _frontend_pattern()
    assert not pattern.match("这是一句普通的话")
    assert not pattern.match("[附件: a.txt] 后面还有字")


def test_filename_with_bracket_is_sanitized():
    """`]` 会把标记拆坏，前端就认不出附件头——上传时就换掉。"""
    from app.services.attachments import sanitize_filename

    assert "]" not in sanitize_filename("a].txt")
    assert "[" not in sanitize_filename("a[1].txt")
    assert "\n" not in sanitize_filename("a\nb.txt")
    assert sanitize_filename("   ") == "upload.txt"


def test_uploaded_filename_with_bracket_is_still_renderable(client, conversation):
    response = _upload(client, conversation["id"], "a].txt", "内容".encode())
    assert response.status_code == 201, response.text
    filename = response.json()["filename"]
    assert "]" not in filename
    assert _frontend_pattern().match(ATTACHMENT_HEADER.format(filename=filename))
