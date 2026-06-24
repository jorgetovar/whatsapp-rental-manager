"""Landlord tools — log payments, query dues, summaries, expenses."""
import uuid
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Key
from strands import tool

from db.client import get_table
from db.models import Issue, Payment
from agent.tools.onboarding import CURRENT_CONTEXT


def _now_str() -> str:
    return datetime.now(timezone.utc).isoformat()


def _current_period() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _landlord_id() -> str:
    return CURRENT_CONTEXT.get("landlordId", "")


def _fmt_amount(amount: int) -> str:
    return f"${amount:,}".replace(",", ".")


def _get_active_leases(landlord_id: str) -> list[dict]:
    resp = get_table("leases").query(
        IndexName="landlordId-index",
        KeyConditionExpression=Key("landlordId").eq(landlord_id),
    )
    return [i for i in resp.get("Items", []) if i.get("status") == "active"]


def _get_tenant_name(landlord_id: str, tenant_phone: str) -> str:
    resp = get_table("tenants").get_item(
        Key={"landlordId": landlord_id, "tenantPhone": tenant_phone}
    )
    item = resp.get("Item", {})
    return item.get("name", tenant_phone)


def _get_property_alias(property_id: str) -> str:
    resp = get_table("properties").get_item(Key={"propertyId": property_id})
    return resp.get("Item", {}).get("alias", property_id)


def _find_lease_by_name_or_phone(landlord_id: str, identifier: str) -> list[dict]:
    """Find active leases matching a tenant name or phone under this landlord."""
    leases = _get_active_leases(landlord_id)
    matches = []
    identifier_lower = identifier.lower().strip()
    for lease in leases:
        phone = lease.get("tenantPhone", "")
        name = _get_tenant_name(landlord_id, phone).lower()
        if identifier_lower in name or identifier_lower in phone:
            matches.append(lease)
    return matches


def _payment_exists(lease_id: str, period: str) -> bool:
    resp = get_table("payments").query(
        IndexName="leaseId-period-index",
        KeyConditionExpression=Key("leaseId").eq(lease_id) & Key("period").eq(period),
    )
    items = resp.get("Items", [])
    return any(i.get("status") == "paid" for i in items)


# ---------------------------------------------------------------------------

@tool
def log_payment(
    tenant_name_or_phone: str,
    amount: int,
    period: str = "",
    method: str = "other",
    paid_date: str = "",
) -> str:
    """Registra un pago recibido de un inquilino. Ej: tenant_name_or_phone='Juan', amount=800000. period en YYYY-MM (vacío = mes actual). method: nequi/daviplata/transfer/cash/other."""
    landlord_id = _landlord_id()
    period = period or _current_period()
    paid_date = paid_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    matches = _find_lease_by_name_or_phone(landlord_id, tenant_name_or_phone)

    if not matches:
        return f"No encontré un inquilino con '{tenant_name_or_phone}'. Verifica el nombre o número."

    if len(matches) > 1:
        names = [
            f"- {_get_tenant_name(landlord_id, m['tenantPhone'])} ({_get_property_alias(m['propertyId'])})"
            for m in matches
        ]
        return "Encontré varios inquilinos:\n" + "\n".join(names) + "\n¿A cuál corresponde el pago?"

    lease = matches[0]
    due_day = int(lease.get("dueDay", 5))
    due_date = f"{period}-{due_day:02d}"

    payment = Payment(
        paymentId=str(uuid.uuid4()),
        landlordId=landlord_id,
        leaseId=lease["leaseId"],
        tenantPhone=lease["tenantPhone"],
        period=period,
        amount=amount,
        method=method,
        status="paid",
        dueDate=due_date,
        paidDate=paid_date,
    )
    get_table("payments").put_item(Item=payment.model_dump())

    tenant_name = _get_tenant_name(landlord_id, lease["tenantPhone"])
    alias = _get_property_alias(lease["propertyId"])
    return (
        f"✅ Pago registrado:\n"
        f"Inquilino: {tenant_name} — {alias}\n"
        f"Monto: {_fmt_amount(amount)}\n"
        f"Período: {period} — Método: {method}"
    )


@tool
def who_owes(period: str = "") -> str:
    """Muestra quién debe el arriendo del período. period en YYYY-MM (vacío = mes actual)."""
    landlord_id = _landlord_id()
    period = period or _current_period()
    leases = _get_active_leases(landlord_id)

    if not leases:
        return "No tienes inmuebles arrendados activos."

    pending = []
    for lease in leases:
        if not _payment_exists(lease["leaseId"], period):
            name = _get_tenant_name(landlord_id, lease["tenantPhone"])
            alias = _get_property_alias(lease["propertyId"])
            canon = int(lease.get("canon", 0))
            pending.append(f"• {name} ({alias}): {_fmt_amount(canon)}")

    month_label = period
    if not pending:
        return f"✅ Todos al día en {month_label}. 🎉"

    lines = [f"📋 Pendientes {month_label}:"] + pending
    return "\n".join(lines)


@tool
def monthly_summary(period: str = "") -> str:
    """Resumen del mes: total recaudado, total pendiente, número de inmuebles activos."""
    landlord_id = _landlord_id()
    period = period or _current_period()
    leases = _get_active_leases(landlord_id)

    total_canon = sum(int(l.get("canon", 0)) for l in leases)
    collected = 0
    paid_count = 0

    for lease in leases:
        if _payment_exists(lease["leaseId"], period):
            collected += int(lease.get("canon", 0))
            paid_count += 1

    pending_count = len(leases) - paid_count
    pending_amount = total_canon - collected

    return (
        f"📊 Resumen {period}\n"
        f"Inmuebles activos: {len(leases)}\n"
        f"Recaudado: {_fmt_amount(collected)} ({paid_count}/{len(leases)} pagos)\n"
        f"Pendiente: {_fmt_amount(pending_amount)} ({pending_count} inquilinos)"
    )


@tool
def list_properties() -> str:
    """Lista todos los inmuebles con su estado, canon y nombre del inquilino si está ocupado."""
    landlord_id = _landlord_id()
    resp = get_table("properties").query(
        IndexName="landlordId-index",
        KeyConditionExpression=Key("landlordId").eq(landlord_id),
    )
    items = resp.get("Items", [])

    if not items:
        return "No tienes inmuebles registrados. Usa add_property para agregar uno."

    lines = ["🏠 Tus inmuebles:"]
    for prop in items:
        status_icon = "🔴" if prop.get("status") == "vacant" else "🟢"
        line = f"{status_icon} *{prop['alias']}* — Canon: {_fmt_amount(int(prop.get('canon', 0)))}"
        if prop.get("status") == "rented":
            leases = _get_active_leases(landlord_id)
            tenant_lease = next((l for l in leases if l.get("propertyId") == prop["propertyId"]), None)
            if tenant_lease:
                name = _get_tenant_name(landlord_id, tenant_lease["tenantPhone"])
                line += f" — Inquilino: {name}"
        lines.append(line)

    return "\n".join(lines)


@tool
def log_expense(
    property_alias: str,
    expense_type: str,
    amount: int,
    description: str = "",
    deductible: bool = True,
) -> str:
    """Registra un gasto de un inmueble. expense_type: repair/tax/admin/other. amount en pesos COP."""
    landlord_id = _landlord_id()

    # Find property by alias
    resp = get_table("properties").query(
        IndexName="landlordId-index",
        KeyConditionExpression=Key("landlordId").eq(landlord_id),
    )
    prop = next(
        (p for p in resp.get("Items", []) if p.get("alias", "").lower() == property_alias.lower()),
        None,
    )
    if not prop:
        return f"No encontré el inmueble '{property_alias}'."

    issue = Issue(
        issueId=str(uuid.uuid4()),
        landlordId=landlord_id,
        propertyId=prop["propertyId"],
        reportedByPhone=landlord_id,
        description=description or expense_type,
        status="logged",
        cost=amount,
        date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    )
    item = issue.model_dump()
    item["expenseType"] = expense_type
    item["deductible"] = deductible
    get_table("issues").put_item(Item=item)

    deductible_label = "deducible" if deductible else "no deducible"
    return (
        f"✅ Gasto registrado:\n"
        f"Inmueble: {prop['alias']} — Tipo: {expense_type}\n"
        f"Monto: {_fmt_amount(amount)} ({deductible_label})\n"
        f"Descripción: {description or '—'}"
    )
