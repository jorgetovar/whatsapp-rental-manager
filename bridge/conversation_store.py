"""Persist Strands Agent conversation history in DynamoDB between Lambda invocations."""
import json
import logging
import time

from db.client import get_table

logger = logging.getLogger(__name__)

_MAX_MESSAGES = 20   # ~10 turns — enough context, safe DynamoDB item size
_TTL_SECONDS = 86400  # 24 h — conversations reset overnight


def _strip_metadata(messages: list) -> list:
    return [{k: v for k, v in m.items() if k != "metadata"} for m in messages]


def load_history(chat_id: str) -> list:
    try:
        item = get_table("conversations").get_item(
            Key={"chatId": str(chat_id)}
        ).get("Item", {})
        return json.loads(item.get("messages", "[]"))
    except Exception:
        logger.exception("Failed to load conversation history for chat %s", chat_id)
        return []


def save_history(chat_id: str, messages: list) -> None:
    try:
        trimmed = _strip_metadata(messages)[-_MAX_MESSAGES:]
        get_table("conversations").put_item(Item={
            "chatId": str(chat_id),
            "messages": json.dumps(trimmed),
            "ttl": int(time.time()) + _TTL_SECONDS,
        })
    except Exception:
        logger.exception("Failed to save conversation history for chat %s", chat_id)
