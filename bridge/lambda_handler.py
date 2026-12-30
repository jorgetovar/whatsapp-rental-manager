"""Telegram webhook Lambda handler — replaces polling for production."""
import asyncio
import hmac
import json
import logging
import os

from telegram import Bot, Update

from agent.agent import create_agent
from agent.tools.onboarding import CURRENT_CONTEXT
from bridge.conversation_store import load_history, save_history
from bridge.role_resolver import resolve_caller_sync
from bridge.telegram_adapter import get_phone_for_user, pick_context

logger = logging.getLogger(__name__)
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

def _verify_signature(secret: str, header: str) -> bool:
    return hmac.compare_digest(secret, header or "")


def _build_user_context(caller: dict) -> str:
    from boto3.dynamodb.conditions import Key
    from db.client import get_table, paginated_query

    landlord_id = caller.get("landlordId", "")
    role = caller.get("role", "")

    base = (
        "\n\nESTADO DEL USUARIO (fijado por el sistema — NUNCA pidas verificación de identidad):\n"
    )
    if role == "landlord":
        landlord = get_table("landlords").get_item(
            Key={"landlordId": landlord_id}
        ).get("Item")
        if landlord:
            name = landlord.get("name", "")
            leases = paginated_query(
                get_table("leases"),
                IndexName="landlordId-index",
                KeyConditionExpression=Key("landlordId").eq(landlord_id),
            )
            active = sum(1 for l in leases if l.get("status") == "active")
            return (
                base +
                f"- Rol: ARRENDADOR — {name}\n"
                f"- Inmuebles activos: {active}\n"
                f"- Ya aceptó política de datos. NO repitas bienvenida."
            )
        return base + "- Rol: ARRENDADOR — nuevo usuario, sigue el flujo de bienvenida."
    elif role == "renter":
        return (
            base +
            "- Rol: INQUILINO — identidad verificada por número de teléfono.\n"
            "- NO pidas nombre, número ni ningún dato de identificación.\n"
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

    bot = Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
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
    # Stable per-message key: Telegram redelivers the same message_id on webhook retries.
    CURRENT_CONTEXT["sourceMessageId"] = (
        f"telegram:{update.effective_chat.id}:{update.message.message_id}"
    )
    _store_chat_id(caller.model_dump(), update.effective_chat.id)

    chat_id = str(update.effective_chat.id)
    try:
        user_ctx = _build_user_context(caller.model_dump())
        agent = create_agent(extra_context=user_ctx, role=caller.role)
        agent.messages = load_history(chat_id)
        response = agent(text)
        reply = str(response)
        save_history(chat_id, agent.messages)
    except Exception:
        logger.exception("Agent error for user %s", user_id)
        reply = "Lo siento, ocurrió un error. Por favor intenta de nuevo. 🙏"

    async def _send(token: str, chat_id: int, text: str) -> None:
        async with Bot(token=token) as b:
            await b.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")

    asyncio.run(_send(os.environ["TELEGRAM_BOT_TOKEN"], update.effective_chat.id, reply))

    return {"statusCode": 200, "body": "ok"}
