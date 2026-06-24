"""Telegram webhook Lambda handler — replaces polling for production."""
import hashlib
import hmac
import json
import logging
import os

from telegram import Bot, Update

from agent.agent import create_agent
from agent.tools.onboarding import CURRENT_CONTEXT
from bridge.role_resolver import resolve_caller_sync
from bridge.telegram_adapter import get_phone_for_user, pick_context

logger = logging.getLogger(__name__)
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

_bot: Bot | None = None


def _get_bot() -> Bot:
    global _bot
    if _bot is None:
        _bot = Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
    return _bot


def _verify_signature(body: str, secret: str, header: str) -> bool:
    expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")


def lambda_handler(event: dict, context) -> dict:
    # Verify Telegram webhook signature
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
    if secret:
        header = (event.get("headers") or {}).get("X-Telegram-Bot-Api-Secret-Token", "")
        if not _verify_signature(event.get("body", ""), secret, header):
            logger.warning("Invalid webhook signature")
            return {"statusCode": 403, "body": "Forbidden"}

    try:
        body = json.loads(event.get("body", "{}"))
    except json.JSONDecodeError:
        return {"statusCode": 400, "body": "Bad request"}

    bot = _get_bot()
    update = Update.de_json(body, bot)

    if not update.message or not update.message.text:
        return {"statusCode": 200, "body": "ok"}

    user_id = update.effective_user.id
    text = update.message.text
    phone = get_phone_for_user(user_id)

    contexts = resolve_caller_sync(phone)
    caller = pick_context(contexts, text)

    CURRENT_CONTEXT.clear()
    CURRENT_CONTEXT.update(caller.model_dump())

    try:
        response = create_agent()(text)
        reply = str(response)
    except Exception:
        logger.exception("Agent error for user %s", user_id)
        reply = "Lo siento, ocurrió un error. Por favor intenta de nuevo. 🙏"

    import asyncio
    asyncio.get_event_loop().run_until_complete(
        bot.send_message(chat_id=update.effective_chat.id, text=reply, parse_mode="Markdown")
    )

    return {"statusCode": 200, "body": "ok"}
