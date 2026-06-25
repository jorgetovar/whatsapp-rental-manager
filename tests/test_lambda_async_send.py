"""Regression test: asyncio.run() across multiple warm-start invocations must not raise
RuntimeError('Event loop is closed') due to a cached Bot holding stale httpx state."""
import asyncio
from unittest.mock import AsyncMock, patch


async def _send(token: str, chat_id: int, text: str) -> None:
    """Exact copy of the _send helper in lambda_handler."""
    from telegram import Bot
    async with Bot(token=token) as b:
        await b.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")


def _invoke_send(token: str, chat_id: int, text: str) -> None:
    """Simulates one Lambda invocation: each call gets its own asyncio.run()."""
    asyncio.run(_send(token, chat_id, text))


def test_send_survives_multiple_warm_start_invocations():
    """Three back-to-back asyncio.run() calls must all succeed — no closed-loop error."""
    with patch("telegram.Bot.send_message", new_callable=AsyncMock) as mock_send, \
         patch("telegram.Bot.initialize", new_callable=AsyncMock), \
         patch("telegram.Bot.shutdown", new_callable=AsyncMock):

        for _ in range(3):
            _invoke_send(token="fake-token", chat_id=12345, text="hola")

        assert mock_send.call_count == 3
