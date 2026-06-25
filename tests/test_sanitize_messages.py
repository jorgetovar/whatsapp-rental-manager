"""Unit tests for conversation history sanitization helpers."""
from bridge.conversation_store import _sanitize_messages, _strip_metadata


# ---------------------------------------------------------------------------
# Helpers to build message fixtures
# ---------------------------------------------------------------------------

def _user_text(text: str) -> dict:
    return {"role": "user", "content": [{"text": text}]}


def _assistant_text(text: str) -> dict:
    return {"role": "assistant", "content": [{"text": text}]}


def _assistant_with_tool(tool_use_id: str) -> dict:
    return {
        "role": "assistant",
        "content": [
            {"text": "Calling tool…"},
            {"toolUse": {"toolUseId": tool_use_id, "name": "log_payment", "input": {}}},
        ],
    }


def _user_tool_result(tool_use_id: str) -> dict:
    return {
        "role": "user",
        "content": [
            {"toolResult": {"toolUseId": tool_use_id, "content": [{"text": "ok"}]}},
        ],
    }


def _user_tool_result_with_text(tool_use_id: str, text: str) -> dict:
    return {
        "role": "user",
        "content": [
            {"toolResult": {"toolUseId": tool_use_id, "content": [{"text": "ok"}]}},
            {"text": text},
        ],
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_empty_returns_empty():
    assert _sanitize_messages([]) == []


def test_normal_conversation_preserved():
    msgs = [
        _user_text("hola"),
        _assistant_text("hola"),
        _user_text("Juan pagó 800k"),
        _assistant_text("✅ Pago registrado"),
    ]
    assert _sanitize_messages(msgs) == msgs


def test_complete_exchange_preserved():
    """A full toolUse/toolResult pair must survive sanitization."""
    msgs = [
        _user_text("Juan pagó 800k"),
        _assistant_with_tool("tid-1"),
        _user_tool_result("tid-1"),
        _assistant_text("✅ Pago registrado"),
    ]
    assert _sanitize_messages(msgs) == msgs


def test_drops_orphaned_leading_tool_result():
    """
    If trimming cuts away the assistant toolUse, the first message becomes a bare
    toolResult user message (no text block).  The sanitizer must drop it — and the
    following assistant reply — so Bedrock doesn't receive an orphaned toolResult.
    """
    orphan_result = _user_tool_result("tid-orphan")
    assistant_reply = _assistant_text("✅ Pago registrado")
    next_user = _user_text("¿quién debe?")
    next_assistant = _assistant_text("Nadie debe")

    msgs = [orphan_result, assistant_reply, next_user, next_assistant]
    sanitized = _sanitize_messages(msgs)

    # The orphaned result and its reply must be dropped; the clean tail survives.
    assert sanitized == [next_user, next_assistant]


def test_drops_dangling_tool_use_at_tail():
    """
    If the last assistant message contains a toolUse but there is no following
    toolResult, the sanitizer drops the dangling assistant message.
    The user message that *triggered* the tool call is preserved so Claude can
    re-attempt on the next invocation without losing the user's intent.
    """
    msgs = [
        _user_text("Juan pagó 800k"),
        _assistant_with_tool("tid-dangling"),  # no following toolResult
    ]
    sanitized = _sanitize_messages(msgs)
    # User message before the dangling assistant toolUse is kept; only the
    # incomplete assistant turn is dropped.
    assert sanitized == [_user_text("Juan pagó 800k")]


def test_drops_assistant_with_incomplete_tool_result():
    """
    An assistant toolUse followed by a user message that lacks the matching
    toolResult ID is dropped — along with everything after it.
    The user message that triggered the broken exchange is preserved.
    """
    msgs = [
        _user_text("Juan pagó 800k"),
        _assistant_with_tool("tid-1"),
        _user_tool_result("tid-WRONG"),  # doesn't cover tid-1
        _assistant_text("✅ Pago registrado"),
    ]
    sanitized = _sanitize_messages(msgs)
    # Only the user message before the broken exchange survives.
    assert sanitized == [_user_text("Juan pagó 800k")]


# ---------------------------------------------------------------------------
# _strip_metadata
# ---------------------------------------------------------------------------

def test_strip_metadata_removes_key():
    msgs = [
        {"role": "user", "content": [{"text": "hi"}], "metadata": {"foo": "bar"}},
        {"role": "assistant", "content": [{"text": "hello"}]},
    ]
    stripped = _strip_metadata(msgs)
    assert "metadata" not in stripped[0]
    assert stripped[1] == {"role": "assistant", "content": [{"text": "hello"}]}


def test_strip_metadata_no_op_when_absent():
    msgs = [{"role": "user", "content": [{"text": "hi"}]}]
    assert _strip_metadata(msgs) == msgs
