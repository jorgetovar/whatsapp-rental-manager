"""Landlord tools — log payments, query dues, summaries, expenses."""
import hashlib
import uuid
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from strands import tool

from db.client import get_table, paginated_query
from db.models import Issue, Payment
from db.payment_balance import get_rent_balance
from agent.tools.onboarding import CURRENT_CONTEXT


def _now_str() -> str:
    return datetime.now(timezone.utc).isoformat()


def _current_period() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _landlord_id() -> str:
    return CURRENT_CONTEXT.get("landlordId", "")


def _require_landlord() -> str | None:
    if CURRENT_CONTEXT.get("role") != "landlord":
        return "Esta función solo está disponible para arrendadores."
    return None


def _fmt_amount(amount: int) -> str:
    return f"${amount:,}".replace(",", ".")


def _get_active_leases(landlord_id: str) -> list[dict]:
    items = paginated_query(
        get_table("leases"),
        IndexName="landlordId-index",
        KeyConditionExpression=Key("landlordId").eq(landlord_id),
    )
    return [i for i in items if i.get("status") == "active"]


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


def _payment_id(lease_id: str, period: str, amount: int) -> str:
    """Stable id for one payment operation, so retries of the same message don't duplicate it.

    Derived from the inbound message that triggered it (set by the bridge as
    CURRENT_CONTEXT["sourceMessageId"]) plus the payment's lease/period/amount, so one
    message that reports several payments still yields distinct ids. Deliberately NOT
    leaseId+period alone: separate messages reporting partial payments must all be kept.
    Without a source message (e.g. scripts), falls back to a random id.
    """
    source = CURRENT_CONTEXT.get("sourceMessageId", "")
    if not source:
        return str(uuid.uuid4())
    digest = hashlib.sha256(f"{source}|{lease_id}|{period}|{amount}".encode()).hexdigest()
    return f"pay_{digest[:32]}"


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
    err = _require_landlord()
    if err:
        return err
    if amount <= 0:
        return "El monto del pago debe ser mayor que cero."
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
        paymentId=_payment_id(lease["leaseId"], period, amount),
        landlordId=landlord_id,
        leaseId=lease["leaseId"],
        tenantPhone=lease["tenantPhone"],
        period=period,
        amount=amount,
        method=method,
        status="paid",
        dueDate=due_date,
        paidDate=paid_date,
        sourceMessageId=CURRENT_CONTEXT.get("sourceMessageId", ""),
    )
    already_recorded = False
    try:
        get_table("payments").put_item(
            Item=payment.model_dump(),
            ConditionExpression="attribute_not_exists(paymentId)",
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        already_recorded = True

    tenant_name = _get_tenant_name(landlord_id, lease["tenantPhone"])
    alias = _get_property_alias(lease["propertyId"])
    header = (
        "✅ Este pago ya estaba registrado (no se duplicó):"
        if already_recorded
        else "✅ Pago registrado:"
    )
    return (
        f"{header}\n"
        f"Inquilino: {tenant_name} — {alias}\n"
        f"Monto: {_fmt_amount(amount)}\n"
        f"Período: {period} — Método: {method}"
    )


@tool
def who_owes(period: str = "") -> str:
    """Muestra quién debe el arriendo del período. period en YYYY-MM (vacío = mes actual)."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()
    period = period or _current_period()
    leases = _get_active_leases(landlord_id)

    if not leases:
        return "No tienes inmuebles arrendados activos."

    pending = []
    for lease in leases:
        balance = get_rent_balance(lease, period)
        if balance.outstanding > 0:
            name = _get_tenant_name(landlord_id, lease["tenantPhone"])
            alias = _get_property_alias(lease["propertyId"])
            pending.append(f"• {name} ({alias}): {_fmt_amount(balance.outstanding)}")

    month_label = period
    if not pending:
        return f"✅ Todos al día en {month_label}. 🎉"

    lines = [f"📋 Pendientes {month_label}:"] + pending
    return "\n".join(lines)


@tool
def monthly_summary(period: str = "") -> str:
    """Resumen del mes: total recaudado, total pendiente, detalle por inmueble."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()
    period = period or _current_period()
    leases = _get_active_leases(landlord_id)

    if not leases:
        return "No tienes inmuebles arrendados activos."

    paid_lines = []
    pending_lines = []
    collected = 0
    total = 0
    pending_amount = 0

    for lease in leases:
        alias = _get_property_alias(lease["propertyId"])
        tenant = _get_tenant_name(landlord_id, lease.get("tenantPhone", ""))
        balance = get_rent_balance(lease, period)
        collected += balance.received
        total += balance.expected
        pending_amount += balance.outstanding
        if balance.outstanding == 0:
            paid_lines.append(f"  ✅ {alias} — {tenant} ({_fmt_amount(balance.received)})")
        else:
            pending_lines.append(
                f"  ⏳ {alias} — {tenant} (recibido: {_fmt_amount(balance.received)}, "
                f"pendiente: {_fmt_amount(balance.outstanding)})"
            )

    lines = [f"📊 *Resumen {period}*\n"]
    if paid_lines:
        lines.append("*Pagaron:*")
        lines.extend(paid_lines)
    if pending_lines:
        lines.append("\n*Pendientes:*")
        lines.extend(pending_lines)
    lines.append(f"\nRecaudado: {_fmt_amount(collected)} de {_fmt_amount(total)}")
    lines.append(f"Pendiente total: {_fmt_amount(pending_amount)}")

    return "\n".join(lines)


@tool
def list_properties() -> str:
    """Lista todos los inmuebles con su estado, canon, nombre del inquilino y fecha de inicio del contrato si está ocupado."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()
    items = paginated_query(
        get_table("properties"),
        IndexName="landlordId-index",
        KeyConditionExpression=Key("landlordId").eq(landlord_id),
    )

    if not items:
        return "No tienes inmuebles registrados. Usa add_property para agregar uno."

    # Use active leases as source of truth — don't rely on property.status field
    all_leases = _get_active_leases(landlord_id)
    lease_by_property = {l["propertyId"]: l for l in all_leases}

    lines = ["🏠 Tus inmuebles:"]
    for prop in items:
        tenant_lease = lease_by_property.get(prop["propertyId"])
        if tenant_lease:
            phone = tenant_lease.get("tenantPhone", "")
            name = _get_tenant_name(landlord_id, phone) if phone else "Sin número"
            due_day = tenant_lease.get("dueDay", "—")
            start_date = tenant_lease.get("startDate", "—")
            line = f"🟢 *{prop['alias']}* — Canon: {_fmt_amount(int(prop.get('canon', 0)))} — Inquilino: {name} (día {due_day}, inicio {start_date})"
        else:
            line = f"🔴 *{prop['alias']}* — Canon: {_fmt_amount(int(prop.get('canon', 0)))} — Vacío"
        lines.append(line)

        admin_fee = int(prop.get("adminFee", 0))
        admin_url = prop.get("adminPaymentUrl", "")
        admin_paid = prop.get("adminPaidThrough", "")
        if admin_fee or admin_url:
            adm_parts = []
            if admin_fee:
                adm_parts.append(f"Adm: {_fmt_amount(admin_fee)}")
            if admin_url:
                adm_parts.append(admin_url)
            if admin_paid:
                adm_parts.append(f"pagado hasta {admin_paid}")
            lines.append("   💳 " + " · ".join(adm_parts))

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
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()

    # Find property by alias
    props = paginated_query(
        get_table("properties"),
        IndexName="landlordId-index",
        KeyConditionExpression=Key("landlordId").eq(landlord_id),
    )
    prop = next(
        (p for p in props if p.get("alias", "").lower() == property_alias.lower()),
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


@tool
def update_tenant(tenant_name: str, new_phone: str = "", new_name: str = "") -> str:
    """Actualiza los datos de un inquilino: su número de celular o su nombre. tenant_name es el nombre actual para identificarlo. new_phone y/o new_name son los nuevos valores."""
    from agent.tools.onboarding import parse_phone as _parse_phone
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()

    # Find the active lease for this tenant by name
    leases = _get_active_leases(landlord_id)
    match = None
    for lease in leases:
        name = _get_tenant_name(landlord_id, lease.get("tenantPhone", ""))
        if tenant_name.lower() in name.lower():
            match = lease
            break

    if not match:
        return f"No encontré un inquilino con el nombre '{tenant_name}'."

    old_phone = match.get("tenantPhone", "")
    alias = _get_property_alias(match["propertyId"])
    changes = []

    if new_phone.strip():
        new_phone_e164 = _parse_phone(new_phone)

        # Update the tenant record (old key → new key)
        if old_phone:
            get_table("tenants").delete_item(
                Key={"landlordId": landlord_id, "tenantPhone": old_phone}
            )
        tenant_name_stored = new_name.strip() or _get_tenant_name(landlord_id, old_phone)
        get_table("tenants").put_item(Item={
            "landlordId": landlord_id,
            "tenantPhone": new_phone_e164,
            "name": tenant_name_stored,
        })

        # Update the lease
        get_table("leases").update_item(
            Key={"leaseId": match["leaseId"]},
            UpdateExpression="SET tenantPhone = :p",
            ExpressionAttributeValues={":p": new_phone_e164},
        )
        changes.append(f"Teléfono: {new_phone_e164}")

    if new_name.strip() and not new_phone.strip():
        # Update name only — tenant record key is the phone
        current_phone = match.get("tenantPhone", "")
        if current_phone:
            get_table("tenants").update_item(
                Key={"landlordId": landlord_id, "tenantPhone": current_phone},
                UpdateExpression="SET #n = :n",
                ExpressionAttributeNames={"#n": "name"},
                ExpressionAttributeValues={":n": new_name.strip()},
            )
        changes.append(f"Nombre: {new_name.strip()}")

    if not changes:
        return "No proporcionaste datos nuevos para actualizar."

    return f"✅ Inquilino de *{alias}* actualizado:\n" + "\n".join(f"• {c}" for c in changes)


@tool
def update_contract_start(property_alias: str, start_date: str) -> str:
    """Actualiza la fecha de inicio de un contrato. start_date en formato YYYY-MM-DD. Úsalo cuando el contrato empezó antes de registrarlo en el sistema."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()

    leases = _get_active_leases(landlord_id)
    pa_lower = property_alias.lower()
    match = next(
        (l for l in leases if pa_lower in _get_property_alias(l["propertyId"]).lower()),
        None,
    )
    if not match:
        return f"No encontré un contrato activo para '{property_alias}'."

    # Validate format
    try:
        from datetime import datetime
        datetime.strptime(start_date, "%Y-%m-%d")
    except ValueError:
        return f"Formato de fecha inválido: '{start_date}'. Usa YYYY-MM-DD, por ejemplo 2024-10-01."

    get_table("leases").update_item(
        Key={"leaseId": match["leaseId"]},
        UpdateExpression="SET startDate = :d",
        ExpressionAttributeValues={":d": start_date},
    )

    alias = _get_property_alias(match["propertyId"])
    return f"✅ Fecha de inicio actualizada para *{alias}*: {start_date}"


@tool
def set_admin_payment(
    property_alias: str,
    admin_fee: int = 0,
    payment_url: str = "",
    paid_through: str = "",
    due_day: int = 0,
    reminder: bool = None,
) -> str:
    """Guarda o actualiza la administración de un inmueble. admin_fee en pesos COP. payment_url es el link del portal (ej. avalpaycenter). paid_through es la fecha hasta la que está pagada en formato YYYY-MM-DD. due_day es el día del mes en que vence la cuota (1-31). reminder=True activa el recordatorio automático ese día; reminder=False lo desactiva. Los campos vacíos/cero/None no sobreescriben lo existente."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()

    props = paginated_query(
        get_table("properties"),
        IndexName="landlordId-index",
        KeyConditionExpression=Key("landlordId").eq(landlord_id),
    )
    prop = next(
        (p for p in props if p.get("alias", "").lower() == property_alias.lower()),
        None,
    )
    if not prop:
        return f"No encontré el inmueble '{property_alias}'."

    if paid_through:
        try:
            datetime.strptime(paid_through, "%Y-%m-%d")
        except ValueError:
            return f"Formato de fecha inválido: '{paid_through}'. Usa YYYY-MM-DD, por ejemplo 2025-06-05."

    if due_day and not (1 <= due_day <= 31):
        return f"due_day debe estar entre 1 y 31, recibí {due_day}."

    updates, values = [], {}
    if admin_fee:
        updates.append("adminFee = :f")
        values[":f"] = admin_fee
    if payment_url:
        updates.append("adminPaymentUrl = :u")
        values[":u"] = payment_url.strip()
    if paid_through:
        updates.append("adminPaidThrough = :p")
        values[":p"] = paid_through
    if due_day:
        updates.append("adminDueDay = :dd")
        values[":dd"] = due_day
    if reminder is not None:
        updates.append("adminReminder = :r")
        values[":r"] = reminder

    if not updates:
        return "No se indicó ningún valor para actualizar."

    get_table("properties").update_item(
        Key={"propertyId": prop["propertyId"]},
        UpdateExpression="SET " + ", ".join(updates),
        ExpressionAttributeValues=values,
    )

    alias = prop["alias"]
    parts = []
    if admin_fee:
        parts.append(f"Administración: {_fmt_amount(admin_fee)}")
    if payment_url:
        parts.append(f"Link: {payment_url.strip()}")
    if paid_through:
        parts.append(f"Pagado hasta: {paid_through}")
    if due_day:
        parts.append(f"Vence día {due_day}")
    if reminder is not None:
        parts.append("Recordatorio activado ✅" if reminder else "Recordatorio desactivado")
    return f"✅ *{alias}* actualizado — " + " · ".join(parts)


@tool
def update_canon(property_alias: str, new_canon: int) -> str:
    """Actualiza el canon mensual de un inmueble y notifica al inquilino. property_alias es el nombre corto del inmueble. new_canon es el nuevo valor en pesos COP."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()

    leases = _get_active_leases(landlord_id)
    pa_lower = property_alias.lower()
    match = next(
        (l for l in leases if pa_lower in _get_property_alias(l["propertyId"]).lower()),
        None,
    )
    if not match:
        return f"No encontré un contrato activo para '{property_alias}'."

    old_canon = int(match.get("canon", 0))
    alias = _get_property_alias(match["propertyId"])

    get_table("leases").update_item(
        Key={"leaseId": match["leaseId"]},
        UpdateExpression="SET canon = :c, canonUpdatedAt = :t",
        ExpressionAttributeValues={":c": new_canon, ":t": _now_str()},
    )
    get_table("properties").update_item(
        Key={"propertyId": match["propertyId"]},
        UpdateExpression="SET canon = :c",
        ExpressionAttributeValues={":c": new_canon},
    )

    tenant_phone = match.get("tenantPhone", "")
    if tenant_phone:
        from agent.notifications import notify_tenant
        tenant_name = _get_tenant_name(landlord_id, tenant_phone)
        notify_tenant(
            landlord_id, tenant_phone,
            (
                f"Hola {tenant_name} 👋 Tu arrendador actualizó el canon del *{alias}* "
                f"de {_fmt_amount(old_canon)} a {_fmt_amount(new_canon)}.\n"
                "El nuevo valor aplica a partir del próximo mes."
            ),
            subject=f"Actualización de canon — {alias}",
        )

    return (
        f"✅ Canon actualizado — *{alias}*\n"
        f"• Anterior: {_fmt_amount(old_canon)}\n"
        f"• Nuevo: {_fmt_amount(new_canon)}\n"
        + ("• Inquilino notificado." if tenant_phone else "• Inquilino sin número — no se envió notificación.")
    )


@tool
def update_tenant_email(tenant_name: str, email: str) -> str:
    """Actualiza el correo electrónico de un inquilino para recibir recordatorios por email. tenant_name es el nombre actual del inquilino. email es el nuevo correo."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()

    leases = _get_active_leases(landlord_id)
    match = None
    for lease in leases:
        name = _get_tenant_name(landlord_id, lease.get("tenantPhone", ""))
        if tenant_name.lower() in name.lower():
            match = lease
            break

    if not match:
        return f"No encontré un inquilino activo con el nombre '{tenant_name}'."

    phone = match.get("tenantPhone", "")
    if not phone:
        return "El inquilino no tiene número registrado; no se puede actualizar el correo."

    get_table("tenants").update_item(
        Key={"landlordId": landlord_id, "tenantPhone": phone},
        UpdateExpression="SET email = :e",
        ExpressionAttributeValues={":e": email.strip().lower()},
    )

    alias = _get_property_alias(match["propertyId"])
    display_name = _get_tenant_name(landlord_id, phone)
    return f"✅ Correo de *{display_name}* ({alias}) actualizado: {email.strip().lower()}"


@tool
def update_my_email(email: str) -> str:
    """Actualiza tu propio correo electrónico para recibir reportes y recordatorios. email es el nuevo correo del arrendador."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()

    get_table("landlords").update_item(
        Key={"landlordId": landlord_id},
        UpdateExpression="SET email = :e",
        ExpressionAttributeValues={":e": email.strip().lower()},
    )
    return f"✅ Tu correo fue actualizado: {email.strip().lower()}"


@tool
def annual_report(year: str = "") -> str:
    """Genera el reporte anual de ingresos y gastos por inmueble para la declaración de renta. year en formato YYYY (vacío = año anterior). Envía el reporte por email si el arrendador tiene correo registrado."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()

    target_year = year.strip() if year.strip() else str(datetime.now(timezone.utc).year - 1)

    # Fetch all leases (active + terminated) for this landlord
    all_leases = paginated_query(
        get_table("leases"),
        IndexName="landlordId-index",
        KeyConditionExpression=Key("landlordId").eq(landlord_id),
    )
    if not all_leases:
        return f"No tienes contratos registrados para {target_year}."

    property_ids = list({l["propertyId"] for l in all_leases})

    # Build propertyId → alias map
    alias_map = {}
    for pid in property_ids:
        alias_map[pid] = _get_property_alias(pid)

    # Income: payments for this year grouped by propertyId
    income_by_prop: dict[str, int] = {pid: 0 for pid in property_ids}
    for lease in all_leases:
        for p in paginated_query(
            get_table("payments"),
            IndexName="leaseId-period-index",
            KeyConditionExpression=Key("leaseId").eq(lease["leaseId"]) & Key("period").begins_with(target_year),
        ):
            if p.get("status") == "paid":
                income_by_prop[lease["propertyId"]] = income_by_prop.get(lease["propertyId"], 0) + int(p.get("amount", 0))

    # Expenses: query issues once for this landlord, group by propertyId (avoids N+1)
    expenses_by_prop: dict[str, list[dict]] = {pid: [] for pid in property_ids}
    for issue in paginated_query(
        get_table("issues"),
        IndexName="landlordId-index",
        KeyConditionExpression=Key("landlordId").eq(landlord_id),
    ):
        pid = issue.get("propertyId")
        if (pid in expenses_by_prop
                and issue.get("status") == "logged"
                and issue.get("date", "").startswith(target_year)):
            expenses_by_prop[pid].append(issue)

    total_income = sum(income_by_prop.values())
    total_expenses = sum(int(e.get("cost", 0)) for exps in expenses_by_prop.values() for e in exps)
    total_deductible = sum(int(e.get("cost", 0)) for exps in expenses_by_prop.values() for e in exps if e.get("deductible", True))
    net_income = total_income - total_deductible

    # Build chat response
    lines = [f"📊 *Reporte anual {target_year}*\n"]
    for pid in property_ids:
        alias = alias_map[pid]
        income = income_by_prop[pid]
        exps = expenses_by_prop[pid]
        exp_total = sum(int(e.get("cost", 0)) for e in exps)
        exp_ded = sum(int(e.get("cost", 0)) for e in exps if e.get("deductible", True))
        net = income - exp_ded
        lines.append(f"🏠 *{alias}*")
        lines.append(f"  Ingresos: {_fmt_amount(income)}")
        if exp_total:
            lines.append(f"  Gastos: {_fmt_amount(exp_total)} ({_fmt_amount(exp_ded)} deducible)")
        lines.append(f"  Neto deducible: {_fmt_amount(net)}")

    lines.append(f"\n*Total ingresos:* {_fmt_amount(total_income)}")
    lines.append(f"*Total gastos deducibles:* {_fmt_amount(total_deductible)}")
    lines.append(f"*Ingreso neto declarable:* {_fmt_amount(net_income)}")

    chat_msg = "\n".join(lines)

    # Send detailed email if the landlord has an email on file
    landlord = get_table("landlords").get_item(Key={"landlordId": landlord_id}).get("Item", {})
    landlord_email = landlord.get("email", "")
    if landlord_email:
        from agent.notifications import send_email
        send_email(
            to_email=landlord_email,
            subject=f"Reporte anual de arriendos — {target_year}",
            text=chat_msg,
        )
        chat_msg += "\n\n📧 También te lo enviamos a tu correo."

    return chat_msg


@tool
def remove_tenant(tenant_name: str, confirm: bool = False) -> str:
    """Elimina un inquilino y su contrato activo. confirm debe ser True para ejecutar el borrado. Úsalo cuando hay un error de registro o el contrato terminó."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()

    leases = _get_active_leases(landlord_id)
    match = None
    for lease in leases:
        name = _get_tenant_name(landlord_id, lease.get("tenantPhone", ""))
        if tenant_name.lower() in name.lower():
            match = lease
            break

    if not match:
        return f"No encontré un inquilino activo con el nombre '{tenant_name}'."

    phone = match.get("tenantPhone", "")
    alias = _get_property_alias(match["propertyId"])
    display_name = _get_tenant_name(landlord_id, phone) if phone else tenant_name

    if not confirm:
        return (
            f"⚠️ ¿Confirmas que quieres eliminar a *{display_name}* ({alias})?\n"
            "Esto borrará el contrato activo. Los pagos registrados se conservan.\n"
            "Responde con 'sí, eliminar a {display_name}' para confirmar."
        )

    # Mark lease as terminated
    get_table("leases").update_item(
        Key={"leaseId": match["leaseId"]},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "terminated"},
    )

    # Mark property as vacant
    get_table("properties").update_item(
        Key={"propertyId": match["propertyId"]},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "vacant"},
    )

    # Remove tenant record if phone exists
    if phone:
        get_table("tenants").delete_item(
            Key={"landlordId": landlord_id, "tenantPhone": phone}
        )

    return (
        f"✅ Inquilino *{display_name}* eliminado.\n"
        f"El inmueble *{alias}* quedó marcado como vacante.\n"
        "Los pagos históricos se conservan para tus registros."
    )
