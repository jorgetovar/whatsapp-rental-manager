"""Scheduled reminders: late-payment nudges, monthly summary, contract anniversaries."""
import logging
from datetime import datetime, timedelta, timezone

from boto3.dynamodb.conditions import Key

from agent.notifications import date_es, notify_landlord, notify_tenant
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
    today = datetime.now(timezone.utc)
    try:
        return today.replace(day=due_day)
    except ValueError:
        next_month = today.replace(day=1) + timedelta(days=32)
        return next_month.replace(day=1) - timedelta(days=1)


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

def job_late_tenant_reminder(force: bool = False):
    """5 days after dueDay, if unpaid, send a friendly nudge to the tenant."""
    today = datetime.now(timezone.utc)
    period = _current_period()

    for lease in _get_all_active_leases():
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
        landlord_name = get_table("landlords").get_item(
            Key={"landlordId": lease["landlordId"]}
        ).get("Item", {}).get("name", "tu arrendador")

        msg = (
            f"Hola 👋 Te escribe el asistente de *{landlord_name}*.\n\n"
            f"Tu arriendo del *{alias}* por {_fmt_amount(canon)} venció hace {GRACE_DAYS} días "
            f"y aún no vemos el pago registrado.\n\n"
            "Si ya lo hiciste, cuéntanos el método (Nequi, Daviplata, transferencia) "
            "para que tu arrendador lo confirme. Si no, ¡recuerda hacerlo pronto! 😊"
        )
        notify_tenant(
            lease["landlordId"], tenant_phone, msg,
            subject=f"Recordatorio de pago — {alias}",
        )
        logger.info("Late tenant reminder sent to %s", tenant_phone)


def job_late_landlord_alert(force: bool = False):
    """5 days after dueDay, if unpaid, alert the landlord."""
    today = datetime.now(timezone.utc)
    period = _current_period()

    for lease in _get_all_active_leases():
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
        period_label = period

        msg = (
            f"💸 *{tenant_name}* ({alias}) lleva {GRACE_DAYS} días sin pagar.\n\n"
            f"Canon: {_fmt_amount(canon)} — período {period_label}\n"
            "Ya le enviamos un recordatorio. Puedes escribir 'quién debe' para ver el resumen completo."
        )
        notify_landlord(
            landlord_id, msg,
            subject=f"Pago pendiente — {tenant_name} ({alias})",
        )
        logger.info("Late landlord alert sent for lease %s", lease["leaseId"])


def job_monthly_summary(force: bool = False):
    """1st of each month: send a summary of the previous month to each landlord."""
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

    for landlord in get_table("landlords").scan().get("Items", []):
        landlord_id = landlord["landlordId"]
        landlord_name = landlord.get("name", "")

        leases_resp = get_table("leases").query(
            IndexName="landlordId-index",
            KeyConditionExpression=Key("landlordId").eq(landlord_id),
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
            summary = (
                f"¡Cerraste {month_label} al 100%! 🎉 Todos tus inquilinos pagaron a tiempo.\n"
                f"Total recaudado: {_fmt_amount(collected)}"
            )
        else:
            summary = (
                f"Así cerró {month_label}:\n"
                f"• Recaudado: {_fmt_amount(collected)} ({len(paid_leases)}/{len(active_leases)} pagos)\n"
                f"• Pendiente: {_fmt_amount(pending)} ({pending_count} inquilino{'s' if pending_count > 1 else ''})\n\n"
                "Escribe 'quién debe' si quieres ver el detalle."
            )

        msg = greeting + summary
        notify_landlord(
            landlord_id, msg,
            subject=f"Resumen de arriendos — {month_label} {year}",
        )
        logger.info("Monthly summary sent to landlord %s", landlord_id)


def job_anniversary_check(force: bool = False):
    """
    Daily: warn landlord 30 days before contract anniversary, and again on the day.
    Colombian law (Ley 820) requires canon adjustments per IPC at each annual renewal.
    """
    today = datetime.now(timezone.utc).date()

    for lease in _get_all_active_leases():
        start_str = lease.get("startDate", "")
        if not start_str:
            continue
        try:
            start = datetime.strptime(start_str, "%Y-%m-%d").date()
        except ValueError:
            continue

        # Skip leases less than 1 year old — no anniversary yet
        if (today - start).days < 300:
            continue

        # Find next anniversary
        try:
            anniversary = start.replace(year=today.year)
        except ValueError:
            anniversary = start.replace(year=today.year, day=28)
        if anniversary < today:
            try:
                anniversary = start.replace(year=today.year + 1)
            except ValueError:
                anniversary = start.replace(year=today.year + 1, day=28)

        days_until = (anniversary - today).days
        if not force and days_until not in (30, 0):
            continue

        landlord_id = lease["landlordId"]
        alias = _get_property_alias(lease["propertyId"])
        canon = _fmt_amount(int(lease.get("canon", 0)))
        tenant_phone = lease.get("tenantPhone", "")
        tenant_name = _get_tenant_name(landlord_id, tenant_phone) if tenant_phone else "Tu inquilino"
        anniversary_str = date_es(anniversary)

        if force or days_until == 30:
            msg = (
                f"📅 *Renovación próxima — {alias}*\n\n"
                f"El contrato de *{tenant_name}* cumple un año el {anniversary_str}.\n"
                f"Canon actual: {canon}.\n\n"
                f"Según la Ley 820, puedes ajustarlo según el IPC vigente.\n"
                f"Escribe 'actualizar canon de {alias}' cuando decidas el nuevo valor."
            )
            notify_landlord(
                landlord_id, msg,
                subject=f"Renovación contrato {alias} en 30 días — {anniversary_str}",
            )
        elif days_until == 0:
            msg = (
                f"🎂 *Aniversario de contrato — {alias}*\n\n"
                f"¡Hoy se cumple un año del contrato de *{tenant_name}*!\n"
                f"Canon actual: {canon}.\n\n"
                f"¿Vas a actualizar el valor? Si es así, escribe el nuevo canon."
            )
            notify_landlord(
                landlord_id, msg,
                subject=f"Aniversario contrato {alias} — actualiza el canon hoy",
            )

        logger.info("Anniversary alert sent to landlord %s for lease %s (days_until=%d)",
                    landlord_id, lease["leaseId"], days_until)


def job_annual_report(force: bool = False):
    """1st of January: send each landlord their annual income/expense report for the prior year."""
    today = datetime.now(timezone.utc)
    if not force and not (today.month == 1 and today.day == 1):
        return

    target_year = str(today.year - 1)

    month_names = {
        1: "enero", 2: "febrero", 3: "marzo", 4: "abril",
        5: "mayo", 6: "junio", 7: "julio", 8: "agosto",
        9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre",
    }

    for landlord in get_table("landlords").scan().get("Items", []):
        landlord_id = landlord["landlordId"]
        landlord_email = landlord.get("email", "")
        landlord_name = landlord.get("name", "")

        leases_resp = get_table("leases").query(
            IndexName="landlordId-index",
            KeyConditionExpression=Key("landlordId").eq(landlord_id),
        )
        all_leases = leases_resp.get("Items", [])
        if not all_leases:
            continue

        property_ids = list({l["propertyId"] for l in all_leases})
        alias_map = {}
        for pid in property_ids:
            alias_map[pid] = get_table("properties").get_item(Key={"propertyId": pid}).get("Item", {}).get("alias", pid)

        income_by_prop: dict[str, int] = {pid: 0 for pid in property_ids}
        for lease in all_leases:
            payments_resp = get_table("payments").query(
                IndexName="leaseId-period-index",
                KeyConditionExpression=Key("leaseId").eq(lease["leaseId"]) & Key("period").begins_with(target_year),
            )
            for p in payments_resp.get("Items", []):
                if p.get("status") == "paid":
                    income_by_prop[lease["propertyId"]] += int(p.get("amount", 0))

        issues_resp = get_table("issues").query(
            IndexName="landlordId-index",
            KeyConditionExpression=Key("landlordId").eq(landlord_id),
        )
        expenses_by_prop: dict[str, list[dict]] = {pid: [] for pid in property_ids}
        for issue in issues_resp.get("Items", []):
            pid = issue.get("propertyId", "")
            if pid in expenses_by_prop and issue.get("status") == "logged" and issue.get("date", "").startswith(target_year):
                expenses_by_prop[pid].append(issue)

        total_income = sum(income_by_prop.values())
        total_deductible = sum(int(e.get("cost", 0)) for exps in expenses_by_prop.values() for e in exps if e.get("deductible", True))
        net_income = total_income - total_deductible

        lines = []
        if landlord_name:
            lines.append(f"Hola {landlord_name} 👋\n")
        lines.append(f"📊 *Reporte anual {target_year}*\n")
        for pid in property_ids:
            alias = alias_map[pid]
            income = income_by_prop[pid]
            exps = expenses_by_prop[pid]
            exp_ded = sum(int(e.get("cost", 0)) for e in exps if e.get("deductible", True))
            net = income - exp_ded
            lines.append(f"🏠 *{alias}*")
            lines.append(f"  Ingresos: {_fmt_amount(income)}")
            if exp_ded:
                lines.append(f"  Gastos deducibles: {_fmt_amount(exp_ded)}")
            lines.append(f"  Neto: {_fmt_amount(net)}")
        lines.append(f"\n*Total ingresos:* {_fmt_amount(total_income)}")
        lines.append(f"*Gastos deducibles:* {_fmt_amount(total_deductible)}")
        lines.append(f"*Ingreso neto declarable:* {_fmt_amount(net_income)}")
        lines.append("\nEscríbenos si tienes preguntas sobre tu declaración de renta.")

        msg = "\n".join(lines)
        notify_landlord(
            landlord_id, msg,
            subject=f"Reporte anual de arriendos — {target_year}",
        )
        logger.info("Annual report sent to landlord %s for year %s", landlord_id, target_year)


def job_admin_fee_reminder(force: bool = False):
    """On adminDueDay, remind landlords with adminReminder=True to pay and verify their admin fee."""
    today = datetime.now(timezone.utc)

    resp = get_table("properties").scan(
        FilterExpression="adminReminder = :t AND adminDueDay > :z",
        ExpressionAttributeValues={":t": True, ":z": 0},
    )
    props = resp.get("Items", [])

    for prop in props:
        due_day = int(prop.get("adminDueDay", 0))
        if not force and today.day != due_day:
            continue

        landlord_id = prop.get("landlordId", "")
        if not landlord_id:
            continue

        alias = prop.get("alias", prop.get("propertyId", "inmueble"))
        admin_fee = int(prop.get("adminFee", 0))
        admin_url = prop.get("adminPaymentUrl", "")

        fee_line = f"Cuota: {_fmt_amount(admin_fee)}" if admin_fee else ""
        url_line = f"Link de pago: {admin_url}" if admin_url else ""

        body_parts = [p for p in [fee_line, url_line] if p]
        body = "\n".join(body_parts)

        msg = (
            f"🏢 *Recordatorio — Administración {alias}*\n\n"
            f"Hoy vence la cuota de administración de *{alias}*.\n"
        )
        if body:
            msg += f"\n{body}\n"
        msg += (
            "\nPor favor verifica que el pago fue procesado correctamente "
            "en el portal antes de darlo por pagado."
        )

        notify_landlord(
            landlord_id, msg,
            subject=f"Administración {alias} — vence hoy, verifica el pago",
        )
        logger.info("Admin fee reminder sent to landlord %s for property %s", landlord_id, prop.get("propertyId"))


def register_jobs(scheduler):
    """Register all reminder jobs with an APScheduler instance (local dev)."""
    from apscheduler.triggers.cron import CronTrigger

    scheduler.add_job(job_late_tenant_reminder, CronTrigger(hour=8, minute=0), id="late_tenant")
    scheduler.add_job(job_late_landlord_alert, CronTrigger(hour=8, minute=5), id="late_landlord")
    scheduler.add_job(job_monthly_summary, CronTrigger(day=1, hour=9, minute=0), id="monthly_summary")
    scheduler.add_job(job_anniversary_check, CronTrigger(hour=9, minute=10), id="anniversary_check")
    scheduler.add_job(job_annual_report, CronTrigger(month=1, day=1, hour=9, minute=30), id="annual_report")
    scheduler.add_job(job_admin_fee_reminder, CronTrigger(hour=8, minute=15), id="admin_fee_reminder")
    logger.info("Reminder jobs registered.")
