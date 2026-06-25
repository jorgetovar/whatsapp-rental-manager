"""Renter tools — check dues, payment history, report issues."""
import uuid
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Key
from strands import tool

from db.client import get_table, paginated_query
from db.models import Issue
from agent.tools.onboarding import CURRENT_CONTEXT


def _now_str() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ctx() -> dict:
    return CURRENT_CONTEXT


def _require_renter() -> str | None:
    if _ctx().get("role") != "renter":
        return "Esta función solo está disponible para inquilinos."
    return None


def _fmt_amount(amount: int) -> str:
    return f"${amount:,}".replace(",", ".")


def _get_lease() -> dict | None:
    lease_id = _ctx().get("leaseId")
    if not lease_id:
        return None
    resp = get_table("leases").get_item(Key={"leaseId": lease_id})
    return resp.get("Item")


def _get_property_alias(property_id: str) -> str:
    resp = get_table("properties").get_item(Key={"propertyId": property_id})
    return resp.get("Item", {}).get("alias", property_id)


def _payment_for_period(lease_id: str, period: str) -> dict | None:
    items = [
        i for i in paginated_query(
            get_table("payments"),
            IndexName="leaseId-period-index",
            KeyConditionExpression=Key("leaseId").eq(lease_id) & Key("period").eq(period),
        )
        if i.get("status") == "paid"
    ]
    return items[0] if items else None


# ---------------------------------------------------------------------------

@tool
def my_dues() -> str:
    """¿Cuánto debo y cuándo es la fecha de pago? Muestra el estado del canon del mes actual."""
    err = _require_renter()
    if err:
        return err

    lease = _get_lease()
    if not lease:
        return "No encontré tu contrato activo."

    alias = _get_property_alias(lease["propertyId"])
    canon = int(lease.get("canon", 0))
    due_day = int(lease.get("dueDay", 5))
    today = datetime.now(timezone.utc)
    period = today.strftime("%Y-%m")

    paid = _payment_for_period(lease["leaseId"], period)
    if paid:
        status = f"✅ Pagado el {paid.get('paidDate', '—')} vía {paid.get('method', '—')}."
    else:
        days_left = due_day - today.day
        if days_left > 0:
            status = f"⏳ Pendiente — vence el {due_day} ({days_left} días)."
        elif days_left == 0:
            status = "⚠️ Vence hoy."
        else:
            status = f"🔴 Vencido hace {abs(days_left)} días."

    return (
        f"🏠 {alias}\n"
        f"Canon: {_fmt_amount(canon)}\n"
        f"Día de pago: {due_day} de cada mes\n"
        f"Estado {period}: {status}"
    )


@tool
def my_payment_history(year: str = "") -> str:
    """¿Cuánto he pagado este año? Muestra el historial de pagos del año indicado (vacío = año actual)."""
    err = _require_renter()
    if err:
        return err

    lease = _get_lease()
    if not lease:
        return "No encontré tu contrato activo."

    year = year or str(datetime.now(timezone.utc).year)
    lease_id = lease["leaseId"]

    payments = sorted(
        paginated_query(
            get_table("payments"),
            IndexName="leaseId-period-index",
            KeyConditionExpression=Key("leaseId").eq(lease_id) & Key("period").begins_with(year),
        ),
        key=lambda p: p.get("period", ""),
    )

    month_names = {
        "01": "Ene", "02": "Feb", "03": "Mar", "04": "Abr",
        "05": "May", "06": "Jun", "07": "Jul", "08": "Ago",
        "09": "Sep", "10": "Oct", "11": "Nov", "12": "Dic",
    }

    total = 0
    lines = [f"📊 Historial de pagos {year}:"]
    for p in payments:
        month_num = p["period"].split("-")[1]
        month = month_names.get(month_num, month_num)
        amount = int(p.get("amount", 0))
        total += amount
        lines.append(f"• {month}: {_fmt_amount(amount)} ✅")

    if not payments:
        lines.append("Sin pagos registrados para este año.")
    else:
        lines.append(f"\nTotal pagado: {_fmt_amount(total)}")

    return "\n".join(lines)


@tool
def report_issue(description: str) -> str:
    """Reporta un problema en el inmueble (daño, mantenimiento, etc.). description es la descripción del problema."""
    err = _require_renter()
    if err:
        return err

    lease = _get_lease()
    if not lease:
        return "No encontré tu contrato activo."

    tenant_phone = _ctx().get("tenantPhone", "")
    issue = Issue(
        issueId=str(uuid.uuid4()),
        landlordId=_ctx().get("landlordId", ""),
        propertyId=lease["propertyId"],
        reportedByPhone=tenant_phone,
        description=description,
        status="open",
        date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    )
    get_table("issues").put_item(Item=issue.model_dump())

    alias = _get_property_alias(lease["propertyId"])
    return (
        f"✅ Problema reportado en {alias}:\n"
        f'"{description}"\n'
        "El arrendador fue notificado. Te avisaremos cuando haya novedades."
    )


@tool
def update_my_email(email: str) -> str:
    """Actualiza tu correo electrónico para recibir recordatorios de pago. email es el nuevo correo del inquilino."""
    err = _require_renter()
    if err:
        return err

    landlord_id = _ctx().get("landlordId", "")
    tenant_phone = _ctx().get("tenantPhone", "")
    if not tenant_phone:
        return "No encontré tu número de teléfono en el sistema."

    get_table("tenants").update_item(
        Key={"landlordId": landlord_id, "tenantPhone": tenant_phone},
        UpdateExpression="SET email = :e",
        ExpressionAttributeValues={":e": email.strip().lower()},
    )
    return f"✅ Tu correo fue actualizado: {email.strip().lower()}\nA partir de ahora recibirás recordatorios en esa dirección."


@tool
def my_contract_info() -> str:
    """Muestra la información básica de tu contrato: inmueble, canon, día de pago, fechas de inicio y fin."""
    err = _require_renter()
    if err:
        return err

    lease = _get_lease()
    if not lease:
        return "No encontré tu contrato activo."

    alias = _get_property_alias(lease["propertyId"])
    canon = int(lease.get("canon", 0))
    end_date = lease.get("endDate") or "Indefinido"

    return (
        f"📄 Tu contrato\n"
        f"Inmueble: {alias}\n"
        f"Canon: {_fmt_amount(canon)} mensual\n"
        f"Día de pago: {lease.get('dueDay', '—')} de cada mes\n"
        f"Inicio: {lease.get('startDate', '—')}\n"
        f"Vencimiento: {end_date}\n"
        f"Incremento: según {lease.get('incrementBasis', 'IPC')}"
    )
