"""Relay text accepted by Octop Gateway's Discord listener to Prism."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import httpx
from octop_gateway.channels.discord import DiscordChannel, DiscordConfig
from octop_gateway.models import InboundMessage, MessageEvent, TextContent

logger = logging.getLogger(__name__)


async def relay(message: InboundMessage, client: httpx.AsyncClient, url: str) -> None:
    text = "\n".join(part.text for part in message.content if isinstance(part, TextContent)).strip()
    if not text:
        return
    metadata = message.metadata
    payload = {
        "event_id": metadata["message_id"],
        "channel_id": metadata["chat_id"],
        "sender_id": metadata["sender_id"],
        "is_group": metadata["chat_type"] == "group",
        "text": text,
    }
    try:
        response = await client.post(url, json=payload)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        logger.error("Prism rejected Discord message (HTTP %d)", exc.response.status_code)
    except httpx.RequestError as exc:
        logger.error("Prism Discord relay failed (%s)", type(exc).__name__)


async def main() -> None:
    url = os.environ["PRISM_DISCORD_WEBHOOK_URL"]
    parsed = urlsplit(url)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if not parsed.hostname or (parsed.scheme != "https" and not (local and parsed.scheme == "http")):
        raise SystemExit("PRISM_DISCORD_WEBHOOK_URL requires HTTPS or loopback HTTP")
    config = DiscordConfig.from_dict(
        {
            "bot_token": os.environ["DISCORD_BOT_TOKEN"],
            "allow_all_channels": False,
            "allowed_channel_ids": os.getenv("DISCORD_ALLOWED_CHANNEL_IDS", ""),
            "allowed_user_ids": os.getenv("DISCORD_ALLOWED_USER_IDS", ""),
        }
    )
    if not config.allowed_channel_ids and not config.allowed_user_ids:
        raise SystemExit("Configure at least one Discord channel or DM user")
    headers = {"X-Prism-Discord-Secret": os.environ["PRISM_DISCORD_BRIDGE_SECRET"]}
    async with httpx.AsyncClient(headers=headers, timeout=15) as client:
        async def process(message: InboundMessage) -> AsyncIterator[MessageEvent]:
            await relay(message, client, url)
            for event in ():
                yield event

        channel = DiscordChannel(process, config=config, channel_id="prism-discord")
        try:
            await channel.start()
            await asyncio.Event().wait()
        finally:
            await channel.stop()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main())
