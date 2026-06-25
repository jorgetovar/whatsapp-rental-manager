"""Resolve a phone number to one or more CallerContext objects."""
import logging

from boto3.dynamodb.conditions import Key

from db.client import get_table, paginated_query
from db.models import CallerContext

logger = logging.getLogger(__name__)


def resolve_caller_sync(phone: str) -> list[CallerContext]:
    """
    Returns a list of CallerContext for the given E.164 phone number.

    - Registered landlord  → [{role: landlord, landlordId: phone}]
    - Active renter        → [{role: renter, landlordId: ..., leaseId: ..., tenantPhone: phone}]
    - Both                 → two contexts (landlord first, then renter)
    - Unknown              → [{role: landlord, landlordId: phone}] (new user → onboarding)
    """
    contexts: list[CallerContext] = []

    try:
        landlords_table = get_table("landlords")
        resp = landlords_table.get_item(Key={"landlordId": phone})
        if resp.get("Item"):
            contexts.append(CallerContext(role="landlord", landlordId=phone))
    except Exception:
        logger.exception("Error checking landlord for %s", phone)

    try:
        leases_table = get_table("leases")
        for item in paginated_query(
            leases_table,
            IndexName="tenantPhone-index",
            KeyConditionExpression=Key("tenantPhone").eq(phone),
        ):
            if item.get("status") == "active":
                contexts.append(
                    CallerContext(
                        role="renter",
                        landlordId=item["landlordId"],
                        leaseId=item["leaseId"],
                        tenantPhone=phone,
                    )
                )
    except Exception:
        logger.exception("Error checking leases for %s", phone)

    if not contexts:
        # Unknown number → treat as new landlord, onboarding will register them
        contexts.append(CallerContext(role="landlord", landlordId=phone))

    return contexts
