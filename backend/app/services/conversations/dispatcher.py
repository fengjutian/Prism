"""Shared conversation execution entry point for every delivery surface.

Web requests, external channels, and scheduled jobs deliberately enter the
agent harness through this module.  Delivery adapters remain responsible for
authentication and transport-specific formatting; execution semantics stay in
one place.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import Conversation, Message
from app.services.agents.runtime.agent_runtime import AgentRuntime
from app.services.conversations.chat_attachments import PreparedAttachment


class ConversationDispatcher:
    """Dispatch conversation turns to the platform-independent agent runtime."""

    def __init__(self, runtime: AgentRuntime | None = None) -> None:
        self._runtime = runtime or AgentRuntime()

    async def respond(
        self,
        db: Session,
        conversation: Conversation,
        content: str,
        *,
        mode: str | None = None,
        image_urls: tuple[str, ...] = (),
        attachments: tuple[PreparedAttachment, ...] = (),
    ) -> tuple[Message, Message]:
        return await self._runtime.respond(
            db,
            conversation,
            content,
            mode=mode,
            image_urls=image_urls,
            attachments=attachments,
        )

    async def respond_stream(
        self,
        db: Session,
        conversation: Conversation,
        content: str,
        *,
        mode: str | None = None,
        image_urls: tuple[str, ...] = (),
        attachments: tuple[PreparedAttachment, ...] = (),
    ) -> AsyncIterator[dict[str, Any]]:
        async for event in self._runtime.respond_stream(
            db,
            conversation,
            content,
            mode=mode,
            image_urls=image_urls,
            attachments=attachments,
        ):
            yield event


conversation_dispatcher = ConversationDispatcher()
