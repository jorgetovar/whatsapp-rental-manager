"""Scheduled reminders: late-payment nudges and monthly summary."""
import logging
from datetime import datetime, timedelta, timezone

from boto3.dynamodb.conditions import Key

from db.client import get_table

logger = logging.getLogger(__name__)

GRACE_DAYS = 5  # days after dueDay before sending any reminder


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


def _due_date_this_month(due_day: int) -> datetime:
    """Return the due date for the current month, clamped to last day if needed."""
    today = datetime.now(timezone.utc)
    try:
        return today.replace(day=due_day)
    except ValueError:
        # due_day > days in month (e.g. day 31 in April)
        next_month = today.replace(day=1) + timedelta(days=32)
        return next_month.replace(day=1) - timedelta(days=1)


# ---------------------------------------------------------------------------
# Notification dispatch — swappable for WhatsApp later
# ---------------------------------------------------------------------------

_send_message_fn = None


def set_send_fn(fn):
    """Register the async send function: fn(phone: str, text: str) -> None."""
    global _send_message_fn
    _send_message_fn = fn


def _send(phone: str, text: str):
    if _send_message_fn is None:
        logger.info("REMINDER → %s:\n%s", phone, text)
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

def job_late_tenant_reminder(force: bool = False):
    """
    Runs daily: 5 days after dueDay, if still unpaid, send a friendly nudge to the tenant.
    force=True skips the date check (for manual testing).
    """
    today = datetime.now(timezone.utc)
    period = _current_period()
    leases = _get_all_active_leases()

    for lease in leases:
        due_day = int(lease.get("dueDay", 0))
        reminder_date = _due_date_this_month(due_day) + timedelta(days=GRACE_DAYS)

        if not force and today.date() != reminder_date.date():
            continue
        if _payment_exists(lease["leaseId"], period):
            continue

        tenant_phone = lease.get("tenantPhone", "")
        if not tenant_phone:
            continue

        canon = int(lease.get("canon", 0))
        alias = _get_property_alias(lease["propertyId"])
        landlord = get_table("landlords").get_item(
            Key={"landlordId": lease["landlordId"]}
        ).get("Item", {})
        landlord_name = landlord.get("name", "tu arrendador")

        msg = (
            f"Hola 👋 Te escribe el asistente de *{landlord_name}*.\n\n"
            f"Tu arriendo del *{alias}* por {_fmt_amount(canon)} venció hace {GRACE_DAYS} días "
            f"y aún no vemos el pago registrado.\n\n"
            "Si ya lo hiciste, cuéntanos el método (Nequi, Daviplata, transferencia) "
            "para que tu arrendador lo confirme. Si no, ¡recuerda hacerlo pronto! 😊"
        )
        _send(tenant_phone, msg)
        logger.info("Late tenant reminder sent to %s", tenant_phone)


def job_late_landlord_alert(force: bool = False):
    """
    Runs daily: 5 days after dueDay, if still unpaid, alert the landlord.
    force=True skips the date check (for manual testing).
    """
    today = datetime.now(timezone.utc)
    period = _current_period()
    leases = _get_all_active_leases()

    for lease in leases:
        due_day = int(lease.get("dueDay", 0))
        reminder_date = _due_date_this_month(due_day) + timedelta(days=GRACE_DAYS)

        if not force and today.date() != reminder_date.date():
            continue
        if _payment_exists(lease["leaseId"], period):
            continue

        landlord_id = lease["landlordId"]
        tenant_phone = lease.get("tenantPhone", "")
        tenant_name = _get_tenant_name(landlord_id, tenant_phone) if tenant_phone else "Inquilino sin número"
        alias = _get_property_alias(lease["propertyId"])
        canon = int(lease.get("canon", 0))

        msg = (
            f"💸 *{tenant_name}* ({alias}) lleva {GRACE_DAYS} días sin pagar.\n\n"
            f"Canon: {_fmt_amount(canon)} — período {period}\n"
            "Ya le enviamos un recordatorio. Puedes escribir 'quién debe' para ver el resumen completo."
        )
        _send(landlord_id, msg)
        logger.info("Late landlord alert sent to %s for lease %s", landlord_id, lease["leaseId"])


def job_monthly_summary(force: bool = False):
    """
    Runs on the 1st of each month: send a summary of the previous month to each landlord.
    force=True skips the date check (for manual testing).
    """
    from boto3.dynamodb.conditions import Key as DKey

    today = datetime.now(timezone.utc)
    if not force and today.day != 1:
        return

    if today.month == 1:
        year, month = today.year - 1, 12
    else:
        year, month = today.year, today.month - 1
    period = f"{year}-{month:02d}"

    month_names = {
        1: "enero", 2: "febrero", 3: "marzo", 4: "abril",
        5: "mayo", 6: "junio", 7: "julio", 8: "agosto",
        9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre",
    }
    month_label = month_names[month]

    resp = get_table("landlords").scan()
    landlords = resp.get("Items", [])

    for landlord in landlords:
        landlord_id = landlord["landlordId"]
        landlord_name = landlord.get("name", "")

        leases_resp = get_table("leases").query(
            IndexName="landlordId-index",
            KeyConditionExpression=DKey("landlordId").eq(landlord_id),
        )
        active_leases = [l for l in leases_resp.get("Items", []) if l.get("status") == "active"]
        if not active_leases:
            continue

        total_canon = sum(int(l.get("canon", 0)) for l in active_leases)
        paid_leases = [l for l in active_leases if _payment_exists(l["leaseId"], period)]
        collected = sum(int(l.get("canon", 0)) for l in paid_leases)
        pending = total_canon - collected
        pending_count = len(active_leases) - len(paid_leases)

        greeting = f"Hola {landlord_name} 👋\n\n" if landlord_name else "Hola 👋\n\n"

        if pending == 0:
            summary = f"¡Cerraste {month_label} al 100%! 🎉 Todos tus inquilinos pagaron a tiempo.\nTotal recaudado: {_fmt_amount(collected)}"
        else:
            summary = (
                f"Así cerró {month_label}:\n"
                f"• Recaudado: {_fmt_amount(collected)} ({len(paid_leases)}/{len(active_leases)} pagos)\n"
                f"• Pendiente: {_fmt_amount(pending)} ({pending_count} inquilino{'s' if pending_count > 1 else ''})\n\n"
                "Escribe 'quién debe' si quieres ver el detalle."
            )

        _send(landlord_id, greeting + summary)
        logger.info("Monthly summary sent to landlord %s", landlord_id)


def register_jobs(scheduler):
    """Register all reminder jobs with an APScheduler instance."""
    from apscheduler.triggers.cron import CronTrigger

    scheduler.add_job(job_late_tenant_reminder, CronTrigger(hour=8, minute=0), id="late_tenant")
    scheduler.add_job(job_late_landlord_alert, CronTrigger(hour=8, minute=5), id="late_landlord")
    scheduler.add_job(job_monthly_summary, CronTrigger(day=1, hour=9, minute=0), id="monthly_summary")
    logger.info("Reminder jobs registered.")
