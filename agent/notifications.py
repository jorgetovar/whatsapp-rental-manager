"""Notification dispatch — Telegram (by stored chatId) and SES email."""
import json
import logging
import os
import urllib.request

logger = logging.getLogger(__name__)

_MONTHS_ES = {
    1: "enero", 2: "febrero", 3: "marzo", 4: "abril",
    5: "mayo", 6: "junio", 7: "julio", 8: "agosto",
    9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre",
}


def date_es(d) -> str:
    """Format a date object as '15 de junio de 2025'."""
    return f"{d.day} de {_MONTHS_ES[d.month]} de {d.year}"


def send_telegram_to_chat(chat_id: str, text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token or not chat_id:
        logger.info("TELEGRAM (no token/chatId) → %s:\n%s", chat_id, text)
        return False
    try:
        payload = json.dumps({
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "Markdown",
        }).encode()
        import ssl
        ctx = ssl.create_default_context()
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            pass
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=10, context=ctx)
        return True
    except Exception:
        logger.exception("Failed to send Telegram to chat %s", chat_id)
        return False


def send_email(to_email: str, subject: str, text: str) -> bool:
    from_email = os.environ.get("SES_FROM_EMAIL", "")
    if not from_email or not to_email:
        logger.info("EMAIL (no from/to) → %s: %s", to_email, subject)
        return False
    import boto3
    try:
        ses = boto3.Session(
            profile_name=os.environ.get("AWS_PROFILE"),
            region_name=os.environ.get("AWS_REGION_NAME", "us-east-1"),
        ).client("ses")
        body_html = _to_html(text)
        ses.send_email(
            Source=from_email,
            Destination={"ToAddresses": [to_email]},
            Message={
                "Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": {
                    "Html": {"Data": body_html, "Charset": "UTF-8"},
                    "Text": {"Data": text, "Charset": "UTF-8"},
                },
            },
        )
        logger.info("Email sent to %s: %s", to_email, subject)
        return True
    except Exception:
        logger.exception("Failed to send email to %s", to_email)
        return False


def notify_landlord(landlord_id: str, text: str, subject: str = ""):
    from db.client import get_table
    landlord = get_table("landlords").get_item(
        Key={"landlordId": landlord_id}
    ).get("Item", {})

    chat_id = landlord.get("telegramChatId", "")
    email = landlord.get("email", "")

    sent = False
    if chat_id:
        sent = send_telegram_to_chat(chat_id, text)
    if not sent:
        logger.info("REMINDER (no chatId) → landlord %s:\n%s", landlord_id, text)

    if email and subject:
        send_email(email, subject, text)


def notify_tenant(landlord_id: str, tenant_phone: str, text: str, subject: str = ""):
    if not tenant_phone:
        return
    from db.client import get_table
    tenant = get_table("tenants").get_item(
        Key={"landlordId": landlord_id, "tenantPhone": tenant_phone}
    ).get("Item", {})

    chat_id = tenant.get("telegramChatId", "")
    email = tenant.get("email", "")

    sent = False
    if chat_id:
        sent = send_telegram_to_chat(chat_id, text)
    if not sent:
        logger.info("REMINDER (no chatId) → tenant %s:\n%s", tenant_phone, text)

    if email and subject:
        send_email(email, subject, text)


def _to_html(text: str) -> str:
    import html
    paragraphs = []
    for line in text.split("\n"):
        # Escape first, then convert *bold* markers to <b> tags
        escaped = html.escape(line.strip())
        import re
        escaped = re.sub(r"\*([^*]+)\*", r"<b>\1</b>", escaped)
        paragraphs.append(f"<p>{escaped}</p>" if escaped else "<br>")
    body = "\n".join(paragraphs)
    return (
        "<html><body style='font-family:Arial,sans-serif;max-width:600px;"
        "margin:0 auto;padding:20px;color:#333'>"
        f"{body}"
        "<hr style='margin-top:30px;border:none;border-top:1px solid #eee'>"
        "<p style='color:#aaa;font-size:12px'>MiArriendoBot — Gestión de arriendos en Colombia</p>"
        "</body></html>"
    )
