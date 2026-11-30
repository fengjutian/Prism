"""聊天附件：上传 → 解析成纯文本 → 发消息时注入上下文。

为什么附件要落库：附件内容必须留在**会话历史**里，否则下一轮
（"那个表格第三行是多少？"）模型就看不到它了。历史里只有消息，
所以附件最终会以消息内容的一部分存在。

注入格式是与前端约定的（前端按 `[附件: 文件名]` 分段渲染）：

```
[附件: report.docx]
<解析出的正文>

[附件: sheet.xlsx]
<解析出的正文>

<用户正文>
```

**只存解析后的文本，不存原始文件。** 原始文件用户自己留着；平台再存一份
就变成了文件托管服务，多一份存储、多一份泄露面、多一份要清理的东西。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Conversation, MessageAttachment

# 与前端共用的分段标记。前端按这个正则把消息拆成「附件块 + 正文」。
ATTACHMENT_HEADER = "[附件: {filename}]"
ATTACHMENT_TRUNCATED = "…（附件内容过长，已截断）"

# 单条消息最多带几个附件
MAX_ATTACHMENTS_PER_MESSAGE = 8

# 文件名里不能出现的字符：会破坏 `[附件: 文件名]` 的标记格式，
# 也可能带进换行把一条消息拆成多行。
_UNSAFE_FILENAME_CHARS = ("[", "]", "\r", "\n", "\t")


def sanitize_filename(filename: str) -> str:
    """清洗文件名，保证它能被附件标记完整包住。

    文件名来自客户端，什么都可能有。`]` 会让 `[附件: a].txt]` 这种名字
    把标记拆坏，前端就认不出哪一行是附件头了——所以在这里就换掉。
    """
    cleaned = "".join("_" if char in _UNSAFE_FILENAME_CHARS else char for char in filename)
    cleaned = cleaned.strip() or "upload.txt"
    return cleaned[:200]


def create_attachment(
    db: Session,
    *,
    conversation: Conversation,
    filename: str,
    data: bytes,
    text: str,
) -> MessageAttachment:
    """登记一个附件（文本已经解析好了）。"""
    attachment = MessageAttachment(
        conversation_id=conversation.id,
        filename=sanitize_filename(filename),
        bytes=len(data),
        text=text,
        chars=len(text),
    )
    db.add(attachment)
    db.flush()
    return attachment


def load_attachments(
    db: Session,
    *,
    conversation_id: str,
    attachment_ids: list[str],
) -> list[MessageAttachment]:
    """按 id 取附件；必须属于这个会话（租户隔离由 ORM 层兜底）。

    找不到就报错，不静默丢弃——静默丢弃会让"文件没生效"变成一句没人查的谜。

    已经被别的消息用过的附件也不给复用：一个附件只属于一条消息。
    复用的话，"附件卡片"会挂在旧消息上，而附件正文又出现在新消息里——
    两边对不上。要再用一次，重新上传（会得到新的附件 id）。
    """
    if not attachment_ids:
        return []
    if len(attachment_ids) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"单条消息最多带 {MAX_ATTACHMENTS_PER_MESSAGE} 个附件",
            status_code=422,
        )
    wanted = list(dict.fromkeys(attachment_ids))
    rows = db.scalars(
        select(MessageAttachment).where(
            MessageAttachment.conversation_id == conversation_id,
            MessageAttachment.id.in_(wanted),
        )
    ).all()
    found = {row.id for row in rows}
    missing = [item for item in wanted if item not in found]
    if missing:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"附件不存在或不属于该会话：{', '.join(missing)}",
            status_code=404,
        )
    used = [row.filename for row in rows if row.message_id is not None]
    if used:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"附件已被其它消息使用，不能重复引用：{', '.join(used)}；"
            "请重新上传后再发",
            status_code=422,
        )
    # 按调用方给的顺序返回
    order = {value: index for index, value in enumerate(wanted)}
    return sorted(rows, key=lambda row: order[row.id])


def build_attachment_block(
    attachments: list[MessageAttachment],
    *,
    max_chars: int,
) -> str:
    """把附件拼成注入上下文的那一块。

    总量受 `max_chars` 限制：附件是用户给的，可以很大，但上下文预算
    不该被它吃光。超了就截断，并**明说截断了**——模型需要知道它看到的
    不完整，否则会基于半截数据编答案。

    截断是「整段放得下就整段放，放不下就截断这一段并到此为止」：
    不做逐段均分，因为均分出来的每段都残缺，模型拿到的是一堆碎纸。
    返回值长度保证 ≤ `max_chars`（含分隔符与截断标记）。
    """
    if not attachments or max_chars <= 0:
        return ""
    parts: list[str] = []
    used = 0
    for attachment in attachments:
        header = ATTACHMENT_HEADER.format(filename=attachment.filename)
        block = f"{header}\n{attachment.text}"
        # 段与段之间用两个换行分隔，第一段前面没有
        separator = 2 if parts else 0
        if used + separator + len(block) <= max_chars:
            parts.append(block)
            used += separator + len(block)
            continue
        # 整段放不下：给这一段留出「头部 + 换行 + 正文 + 截断标记」的空间
        room = max_chars - used - separator - len(header) - 1 - len(ATTACHMENT_TRUNCATED)
        if room <= 0:
            break
        parts.append(f"{header}\n{attachment.text[:room]}{ATTACHMENT_TRUNCATED}")
        break
    return "\n\n".join(parts)


def link_attachments(
    db: Session,
    *,
    message_id: str,
    conversation_id: str,
    attachment_ids: list[str],
) -> int:
    """把附件挂到消息上，返回实际挂上的条数。

    走 ORM 而不是批量 UPDATE：租户隔离是靠 `with_loader_criteria` 做的，
    那套机制作用在 ORM 查询上；批量 UPDATE 不走同一条路径，手写 tenant 条件
    又会和它重复。这里宁可多查几行（最多 8 行），也不要漏掉租户边界。
    """
    if not attachment_ids:
        return 0
    rows = db.scalars(
        select(MessageAttachment).where(
            MessageAttachment.conversation_id == conversation_id,
            MessageAttachment.id.in_(attachment_ids),
        )
    ).all()
    linked = 0
    for row in rows:
        # 已被别的消息引用过的不改写：一个附件只属于一条消息
        if row.message_id is not None:
            continue
        row.message_id = message_id
        linked += 1
    return linked


def list_attachments(
    db: Session,
    *,
    conversation_id: str,
    limit: int | None = None,
    offset: int = 0,
) -> list[MessageAttachment]:
    """列出会话里的附件（按创建时间）。"""
    query = (
        select(MessageAttachment)
        .where(MessageAttachment.conversation_id == conversation_id)
        .order_by(MessageAttachment.created_at.asc(), MessageAttachment.id)
    )
    if limit is not None:
        query = query.limit(limit).offset(offset)
    elif offset:
        query = query.offset(offset)
    return list(db.scalars(query).all())
