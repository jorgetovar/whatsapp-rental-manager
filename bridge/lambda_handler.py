"""Telegram webhook Lambda handler — replaces polling for production."""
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


def _verify_signature(secret: str, header: str) -> bool:
    return hmac.compare_digest(secret, header or "")


def _build_user_context(caller: dict) -> str:
    from boto3.dynamodb.conditions import Key
    from db.client import get_table

    landlord_id = caller.get("landlordId", "")
    role = caller.get("role", "")

    if role == "landlord":
        landlord = get_table("landlords").get_item(
            Key={"landlordId": landlord_id}
        ).get("Item")
        if landlord:
            name = landlord.get("name", "")
            leases = get_table("leases").query(
                IndexName="landlordId-index",
                KeyConditionExpression=Key("landlordId").eq(landlord_id),
            ).get("Items", [])
            active = sum(1 for l in leases if l.get("status") == "active")
            return (
                f"\n\nESTADO DEL USUARIO:\n"
                f"- Ya registrado como arrendador: {name}\n"
                f"- Inmuebles activos: {active}\n"
                f"- NO repitas bienvenida ni pidas aceptar política de datos.\n"
                f"- Ve directo a ayudar con lo que pide."
            )
        return (
            "\n\nESTADO DEL USUARIO:\n"
            "- Nuevo arrendador, sigue el flujo de bienvenida."
        )
    elif role == "renter":
        return (
            "\n\nESTADO DEL USUARIO:\n"
            "- Inquilino con contrato activo.\n"
            "- NO repitas bienvenida ni pidas datos de registro.\n"
            "- Ve directo a ayudar con sus consultas."
        )
    return ""


def _store_chat_id(caller: dict, chat_id: int):
    from db.client import get_table
    chat_id_str = str(chat_id)
    try:
        if caller.get("role") == "landlord":
            get_table("landlords").update_item(
                Key={"landlordId": caller["landlordId"]},
                UpdateExpression="SET telegramChatId = :c",
                ExpressionAttributeValues={":c": chat_id_str},
            )
        elif caller.get("role") == "renter" and caller.get("tenantPhone"):
            get_table("tenants").update_item(
                Key={"landlordId": caller["landlordId"], "tenantPhone": caller["tenantPhone"]},
                UpdateExpression="SET telegramChatId = :c",
                ExpressionAttributeValues={":c": chat_id_str},
            )
    except Exception:
        logger.exception("Failed to store chatId for %s", caller.get("landlordId"))


def lambda_handler(event: dict, context) -> dict:
    # Verify Telegram webhook signature
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
    if secret:
        header = (event.get("headers") or {}).get("X-Telegram-Bot-Api-Secret-Token", "")
        if not _verify_signature(secret, header):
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
    _store_chat_id(caller.model_dump(), update.effective_chat.id)

    try:
        user_ctx = _build_user_context(caller.model_dump())
        response = create_agent(extra_context=user_ctx)(text)
        reply = str(response)
    except Exception:
        logger.exception("Agent error for user %s", user_id)
        reply = "Lo siento, ocurrió un error. Por favor intenta de nuevo. 🙏"

    import asyncio
    asyncio.get_event_loop().run_until_complete(
        bot.send_message(chat_id=update.effective_chat.id, text=reply, parse_mode="Markdown")
    )

    return {"statusCode": 200, "body": "ok"}
