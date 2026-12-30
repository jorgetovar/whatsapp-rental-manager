"""Onboarding tools — register landlord, properties, and tenant leases."""
import re
import uuid
from datetime import datetime, timezone

from strands import tool

from db.client import get_table, paginated_query
from db.models import ConsentRecord, Landlord, Lease, Property, Tenant

# Set by the bridge before each agent invocation; tools read caller context from here.
CURRENT_CONTEXT: dict = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _landlord_id() -> str:
    return CURRENT_CONTEXT.get("landlordId", "")


def _require_landlord() -> str | None:
    if CURRENT_CONTEXT.get("role") != "landlord":
        return "Esta función solo está disponible para arrendadores."
    return None


# ---------------------------------------------------------------------------
# Money / phone parsers (exposed as tools so the agent can call them inline)
# ---------------------------------------------------------------------------

@tool
def parse_money(text: str) -> int:
    """Convierte texto de dinero colombiano a entero en pesos. Ej: '800k'->800000, '1.5M'->1500000, '800.000'->800000."""
    text = text.strip().lower().replace(",", "").replace(" ", "")
    text = text.replace("$", "").replace("cop", "")

    multiplier = 1
    if text.endswith("m"):
        multiplier = 1_000_000
        text = text[:-1]
    elif text.endswith("k"):
        multiplier = 1_000
        text = text[:-1]
    elif "mil" in text:
        multiplier = 1_000
        text = re.sub(r"[^\d.]", "", text)

    if multiplier == 1:
        text = text.replace(".", "")  # plain number → dots are thousands separators
    # else: keep dot as decimal point so "1.5M" → 1.5 * 1_000_000 = 1_500_000
    try:
        return int(float(text) * multiplier)
    except ValueError:
        return 0


@tool
def parse_phone(text: str) -> str:
    """Normaliza un número colombiano a E.164 (+57...). Siempre asume prefijo Colombia (+57). Acepta: 3001234567, 300 123 4567, 57-300-123-4567, +573001234567."""
    digits = re.sub(r"\D", "", text)
    # Strip leading 57 or 0057 if already present
    if digits.startswith("0057"):
        digits = digits[4:]
    elif digits.startswith("57") and len(digits) == 12:
        digits = digits[2:]
    # Now digits should be 10-digit Colombian mobile number
    if len(digits) == 10:
        return f"+57{digits}"
    # Already full with +57 stripped — best effort
    return f"+57{digits}"


# ---------------------------------------------------------------------------
# Consent
# ---------------------------------------------------------------------------

@tool
def accept_consent(channel: str = "telegram") -> str:
    """Registra el consentimiento de tratamiento de datos personales (Ley 1581 de 2012). Debe llamarse antes de guardar cualquier dato personal."""
    err = _require_landlord()
    if err:
        return err
    phone = _landlord_id()
    if not phone:
        return "Error: no se pudo identificar el número del usuario."

    consent = ConsentRecord(
        consentId=str(uuid.uuid4()),
        subjectPhone=phone,
        scope="data_treatment",
        timestamp=_now(),
        channel=channel,
    )
    get_table("consent_records").put_item(Item=consent.model_dump())
    return (
        "✅ Consentimiento registrado. Gracias por aceptar la política de tratamiento de datos. "
        "Tus datos serán usados únicamente para la gestión de tus arriendos."
    )


# ---------------------------------------------------------------------------
# Landlord registration
# ---------------------------------------------------------------------------

@tool
def save_landlord(name: str, email: str = "", tax_id: str = "") -> str:
    """Guarda la información del arrendador. name es el nombre completo."""
    err = _require_landlord()
    if err:
        return err
    phone = _landlord_id()
    if not phone:
        return "Error: no se pudo identificar el número."

    landlord = Landlord(
        landlordId=phone,
        name=name,
        phone=phone,
        email=email,
        taxId=tax_id,
        createdAt=_now(),
    )
    get_table("landlords").put_item(Item=landlord.model_dump())
    return f"✅ Arrendador registrado: {name}. Ya puedes agregar tus inmuebles."


# ---------------------------------------------------------------------------
# Property
# ---------------------------------------------------------------------------

@tool
def add_property(alias: str, canon: int, due_day: int = 5, address: str = "", city: str = "") -> str:
    """Registra un inmueble. alias es el nombre corto (ej: 'Apto 2'), canon es el valor mensual en pesos COP, due_day es el día de pago (1-28)."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()
    if not landlord_id:
        return "Error: no se pudo identificar el arrendador."
    property_id = str(uuid.uuid4())[:8]

    prop = Property(
        propertyId=property_id,
        landlordId=landlord_id,
        alias=alias,
        address=address,
        city=city,
        canon=canon,
        status="vacant",
    )
    get_table("properties").put_item(Item=prop.model_dump())
    return (
        f"✅ Inmueble registrado: *{alias}* — Canon: ${canon:,} — Día de pago: {due_day}.\n"
        f"ID: {property_id}\n"
        "¿Deseas agregar un inquilino para este inmueble?"
    )


# ---------------------------------------------------------------------------
# Tenant + Lease
# ---------------------------------------------------------------------------

@tool
def add_tenant_lease(
    property_id: str,
    tenant_name: str,
    canon: int,
    due_day: int,
    tenant_phone: str = "",
    tenant_email: str = "",
    start_date: str = "",
) -> str:
    """Asocia un inquilino a un inmueble y crea el contrato. property_id puede ser el alias del inmueble (ej: 'Apto 2') o su ID interno. tenant_phone y tenant_email son opcionales."""
    err = _require_landlord()
    if err:
        return err
    landlord_id = _landlord_id()
    if not landlord_id:
        return "Error: no se pudo identificar el arrendador."
    start = start_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Resolve alias to UUID if the model passed the display name instead of the ID
    from boto3.dynamodb.conditions import Key as DKey
    matched = next(
        (p for p in paginated_query(
            get_table("properties"),
            IndexName="landlordId-index",
            KeyConditionExpression=DKey("landlordId").eq(landlord_id),
        )
        if p.get("alias", "").lower() == property_id.lower() or p.get("propertyId") == property_id),
        None,
    )
    if not matched:
        return f"No encontré el inmueble '{property_id}'. Verifica el nombre con 'mis inmuebles'."
    property_id = matched["propertyId"]

    # Use a placeholder phone if not provided so the lease can still be created
    tenant_phone_e164 = parse_phone(tenant_phone) if tenant_phone.strip() else ""

    if tenant_phone_e164:
        tenant = Tenant(
            landlordId=landlord_id,
            tenantPhone=tenant_phone_e164,
            name=tenant_name,
            email=tenant_email.strip(),
        )
        get_table("tenants").put_item(Item=tenant.model_dump())

    lease_id = str(uuid.uuid4())
    lease = Lease(
        leaseId=lease_id,
        landlordId=landlord_id,
        propertyId=property_id,
        tenantPhone=tenant_phone_e164,
        canon=canon,
        dueDay=due_day,
        startDate=start,
        status="active",
    )
    get_table("leases").put_item(Item=lease.model_dump())

    # Mark property as rented
    get_table("properties").update_item(
        Key={"propertyId": property_id},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "rented"},
    )

    if tenant_phone_e164:
        contact_line = f"Contacto: {tenant_phone_e164}"
    else:
        contact_line = "Sin número registrado — solo tú verás este contrato."

    return (
        f"✅ Inquilino *{tenant_name}* registrado.\n"
        f"{contact_line}\n"
        f"Canon: ${canon:,} — Día de pago: {due_day} de cada mes.\n"
        f"Contrato ID: {lease_id[:8]}"
    )
