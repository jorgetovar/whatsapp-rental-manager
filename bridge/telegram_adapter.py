"""Telegram bot adapter — bridges Telegram messages to the Strands rental agent."""
import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters

from agent.agent import create_agent
from agent.tools.onboarding import CURRENT_CONTEXT
from bridge.role_resolver import resolve_caller_sync

load_dotenv()
logger = logging.getLogger(__name__)

DEV_PHONE_MAP_PATH = Path("dev_phone_map.json")

# Per-user agent instances to maintain conversation history across turns
_agent_sessions: dict[int, object] = {}

RENTER_KEYWORDS = [
    "cuándo pago", "cuando pago", "cuánto debo", "cuanto debo",
    "mi contrato", "modo inquilino", "modo arrendatario", "pagos del año", "he pagado",
    "calentador", "daño", "reparación", "problema",
]


def load_dev_phone_map() -> dict:
    if DEV_PHONE_MAP_PATH.exists():
        return json.loads(DEV_PHONE_MAP_PATH.read_text())
    return {}


def get_phone_for_user(user_id: int) -> str | None:
    """
    Dev mode: look up phone from dev_phone_map.json.
    Prod (WhatsApp): bridge receives the carrier-verified number from EUM.
    Returns None if the user is not registered in the dev map.
    """
    phone_map = load_dev_phone_map()
    return phone_map.get(str(user_id))


def pick_context(contexts, message_text: str):
    """If the caller has multiple roles, pick based on message intent."""
    if len(contexts) == 1:
        return contexts[0]

    msg_lower = message_text.lower()
    if any(kw in msg_lower for kw in RENTER_KEYWORDS):
        renter = next((c for c in contexts if c.role == "renter"), None)
        if renter:
            return renter

    # Explicit mode switch
    if "modo inquilino" in msg_lower or "modo arrendatario" in msg_lower:
        renter = next((c for c in contexts if c.role == "renter"), None)
        if renter:
            return renter
    if "modo arrendador" in msg_lower or "soy arrendador" in msg_lower or "mis inquilinos" in msg_lower:
        landlord = next((c for c in contexts if c.role == "landlord"), None)
        if landlord:
            return landlord

    # Default to landlord context when ambiguous
    return next((c for c in contexts if c.role == "landlord"), contexts[0])


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    text = update.message.text or ""

    phone = get_phone_for_user(user_id)
    if phone is None:
        logger.warning("Unregistered Telegram user_id=%s attempted to use the bot", user_id)
        await update.message.reply_text(
            f"Lo siento, tu número no está registrado para usar este bot. "
            f"Comparte tu ID de Telegram con el administrador para que te agregue: `{user_id}` 🔒",
            parse_mode="Markdown"
        )
        return

    contexts = resolve_caller_sync(phone)
    caller = pick_context(contexts, text)

    # Set caller context for all tools
    CURRENT_CONTEXT.clear()
    CURRENT_CONTEXT.update(caller.model_dump())
    CURRENT_CONTEXT["sourceMessageId"] = (
        f"telegram:{update.effective_chat.id}:{update.message.message_id}"
    )

    # Reuse agent per (user, role) so tool exposure matches the active role
    # and conversation history does not leak across landlord/renter modes.
    session_key = (user_id, caller.role)
    if session_key not in _agent_sessions:
        _agent_sessions[session_key] = create_agent(role=caller.role)
    rental_agent = _agent_sessions[session_key]

    try:
        response = rental_agent(text)
        reply = str(response)
    except Exception:
        logger.exception("Agent error for user %s", user_id)
        reply = "Lo siento, ocurrió un error. Por favor intenta de nuevo. 🙏"

    await update.message.reply_text(reply, parse_mode="Markdown")


async def send_message_to_phone(phone: str, text: str) -> None:
    """Send a proactive message to a phone number (for reminders).
    Requires the phone to be in dev_phone_map.json (reverse lookup).
    """
    phone_map = load_dev_phone_map()
    user_id = next((uid for uid, p in phone_map.items() if p == phone), None)
    if user_id is None:
        logger.warning("No Telegram user_id for phone %s — reminder not sent", phone)
        return

    app = _get_app()
    if app:
        await app.bot.send_message(chat_id=int(user_id), text=text, parse_mode="Markdown")


_app_instance = None


def _get_app():
    return _app_instance


def build_app() -> Application:
    global _app_instance
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    app = Application.builder().token(token).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    _app_instance = app
    return app
