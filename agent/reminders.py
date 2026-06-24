"""Scheduled reminders: rent-due alerts, late-payment notices, monthly summary."""
import logging
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Key

from db.client import get_table

logger = logging.getLogger(__name__)


def _fmt_amount(amount: int) -> str:
    return f"${amount:,}".replace(",", ".")


def _current_period() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _payment_exists(lease_id: str, period: str) -> bool:
    resp = get_table("payments").query(
        IndexName="leaseId-period-index",
        KeyConditionExpression=Key("leaseId").eq(lease_id) & Key("period").eq(period),
    )
    return any(i.get("status") == "paid" for i in resp.get("Items", []))


def _get_all_active_leases() -> list[dict]:
    """Scan all active leases across all landlords (used only by scheduler)."""
    resp = get_table("leases").scan(
        FilterExpression="#s = :active",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":active": "active"},
    )
    return resp.get("Items", [])


def _get_tenant_name(landlord_id: str, tenant_phone: str) -> str:
    resp = get_table("tenants").get_item(
        Key={"landlordId": landlord_id, "tenantPhone": tenant_phone}
    )
    return resp.get("Item", {}).get("name", tenant_phone)


def _get_property_alias(property_id: str) -> str:
    resp = get_table("properties").get_item(Key={"propertyId": property_id})
    return resp.get("Item", {}).get("alias", property_id)


def _get_landlord(landlord_id: str) -> dict:
    resp = get_table("landlords").get_item(Key={"landlordId": landlord_id})
    return resp.get("Item", {})


# ---------------------------------------------------------------------------
# Notification dispatch — swappable for WhatsApp later
# ---------------------------------------------------------------------------

# Injected by main.py after the Telegram Application is built
_send_message_fn = None


def set_send_fn(fn):
    """Register the async send function: fn(phone: str, text: str) -> None."""
    global _send_message_fn
    _send_message_fn = fn


def _send(phone: str, text: str):
    if _send_message_fn is None:
        logger.info("REMINDER → %s: %s", phone, text)
        return
    import asyncio
    try:
        loop = asyncio.get_event_loop()
        loop.create_task(_send_message_fn(phone, text))
    except RuntimeError:
        logger.warning("No running event loop for reminder to %s", phone)


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

def job_rent_due_reminder():
    """Runs daily: on dueDay, notify the tenant that rent is due today."""
    today = datetime.now(timezone.utc)
    today_day = today.day
    period = _current_period()
    leases = _get_all_active_leases()

    for lease in leases:
        if int(lease.get("dueDay", 0)) != today_day:
            continue
        if _payment_exists(lease["leaseId"], period):
            continue

        tenant_phone = lease.get("tenantPhone", "")
        if not tenant_phone:
            continue  # no phone registered — landlord-only ledger, skip tenant reminder

        canon = int(lease.get("canon", 0))
        alias = _get_property_alias(lease["propertyId"])

        msg = (
            f"Hola 👋 Te recuerdo que tu arriendo del *{alias}* "
            f"({_fmt_amount(canon)}) vence *hoy, día {today_day}*. "
            "Recuerda hacer tu pago a tiempo. ¡Gracias!"
        )
        _send(tenant_phone, msg)
        logger.info("Rent-due reminder sent to %s", tenant_phone)


def job_late_payment_alert():
    """Runs daily: day after dueDay, alert the landlord about unpaid leases."""
    today = datetime.now(timezone.utc)
    period = _current_period()
    leases = _get_all_active_leases()

    for lease in leases:
        due_day = int(lease.get("dueDay", 0))
        if today.day != due_day + 1:
            continue
        if _payment_exists(lease["leaseId"], period):
            continue

        landlord_id = lease["landlordId"]
        tenant_name = _get_tenant_name(landlord_id, lease["tenantPhone"])
        alias = _get_property_alias(lease["propertyId"])
        canon = int(lease.get("canon", 0))

        msg = (
            f"⚠️ *{tenant_name}* ({alias}) aún no ha pagado el arriendo de {period} "
            f"({_fmt_amount(canon)}). Venció ayer, día {due_day}."
        )
        _send(landlord_id, msg)
        logger.info("Late-payment alert sent to landlord %s for lease %s", landlord_id, lease["leaseId"])


def job_monthly_summary():
    """Runs on the 1st of each month: send summary to each landlord."""
    from boto3.dynamodb.conditions import Key as DKey

    today = datetime.now(timezone.utc)
    # Use previous month as the summary period
    if today.month == 1:
        year, month = today.year - 1, 12
    else:
        year, month = today.year, today.month - 1
    period = f"{year}-{month:02d}"

    # Get all landlords
    landlords_table = get_table("landlords")
    resp = landlords_table.scan()
    landlords = resp.get("Items", [])

    for landlord in landlords:
        landlord_id = landlord["landlordId"]

        leases_resp = get_table("leases").query(
            IndexName="landlordId-index",
            KeyConditionExpression=DKey("landlordId").eq(landlord_id),
        )
        active_leases = [l for l in leases_resp.get("Items", []) if l.get("status") == "active"]

        if not active_leases:
            continue

        total_canon = sum(int(l.get("canon", 0)) for l in active_leases)
        collected = sum(
            int(l.get("canon", 0))
            for l in active_leases
            if _payment_exists(l["leaseId"], period)
        )
        pending = total_canon - collected

        msg = (
            f"📊 *Resumen {period}*\n"
            f"Inmuebles activos: {len(active_leases)}\n"
            f"Recaudado: {_fmt_amount(collected)}\n"
            f"Pendiente: {_fmt_amount(pending)}\n"
            "Escribe 'resumen del mes' para ver el detalle."
        )
        _send(landlord_id, msg)
        logger.info("Monthly summary sent to landlord %s", landlord_id)


def register_jobs(scheduler):
    """Register all reminder jobs with an APScheduler instance."""
    from apscheduler.triggers.cron import CronTrigger

    scheduler.add_job(job_rent_due_reminder, CronTrigger(hour=8, minute=0), id="rent_due")
    scheduler.add_job(job_late_payment_alert, CronTrigger(hour=8, minute=5), id="late_payment")
    scheduler.add_job(job_monthly_summary, CronTrigger(day=1, hour=9, minute=0), id="monthly_summary")
    logger.info("Reminder jobs registered.")
