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


# Battle-tested: shipped the 20-message sliding window without this function.
# Around turn 10, Bedrock returned ValidationException: Expected toolResult blocks —
# the window was cutting mid tool-call/result pair. See ARCHITECTURE.md §7 for the story.
def _sanitize_messages(messages: list) -> list:
    """
    Remove incomplete tool-use/tool-result pairs that arise when the message
    list is trimmed mid-exchange.  Two invariants are enforced:

    1. The first message must be a user message with at least one text block
       (not a bare toolResult orphaned by trimming its parent toolUse away).
    2. Every assistant message that contains toolUse blocks must be immediately
       followed by a user message whose content covers all those IDs with
       matching toolResult blocks.  If the exchange is incomplete the assistant
       message — and everything after it — is dropped.
    """
    if not messages:
        return messages

    # Drop leading user messages that only contain toolResult blocks (their
    # corresponding assistant toolUse was trimmed away).
    start = 0
    while start < len(messages):
        msg = messages[start]
        if msg.get("role") != "user":
            break
        content = msg.get("content", [])
        has_text = any(isinstance(b, dict) and "text" in b for b in content)
        if has_text:
            break
        start += 1
        # Also skip the assistant reply that follows this orphaned toolResult.
        if start < len(messages) and messages[start].get("role") == "assistant":
            start += 1

    messages = messages[start:]

    # Drop any assistant message whose toolUse is not matched by the next
    # message's toolResult blocks (incomplete exchange at the tail).
    sanitized = []
    i = 0
    while i < len(messages):
        msg = messages[i]
        content = msg.get("content", [])
        tool_use_ids = {
            block["toolUse"]["toolUseId"]
            for block in content
            if isinstance(block, dict) and "toolUse" in block
        }

        if tool_use_ids and msg.get("role") == "assistant":
            next_msg = messages[i + 1] if i + 1 < len(messages) else None
            if next_msg is None:
                break  # dangling toolUse at end — drop it
            next_content = next_msg.get("content", [])
            result_ids = {
                block["toolResult"]["toolUseId"]
                for block in next_content
                if isinstance(block, dict) and "toolResult" in block
            }
            if not tool_use_ids.issubset(result_ids):
                break  # missing toolResult — drop from here

        sanitized.append(msg)
        i += 1

    return sanitized


def load_history(chat_id: str) -> list:
    try:
        item = get_table("conversations").get_item(
            Key={"chatId": str(chat_id)}
        ).get("Item", {})
        messages = json.loads(item.get("messages", "[]"))
        return _sanitize_messages(messages)
    except Exception:
        logger.exception("Failed to load conversation history for chat %s", chat_id)
        return []


def save_history(chat_id: str, messages: list) -> None:
    try:
        trimmed = _sanitize_messages(_strip_metadata(messages)[-_MAX_MESSAGES:])
        get_table("conversations").put_item(Item={
            "chatId": str(chat_id),
            "messages": json.dumps(trimmed),
            "ttl": int(time.time()) + _TTL_SECONDS,
        })
    except Exception:
        logger.exception("Failed to save conversation history for chat %s", chat_id)
