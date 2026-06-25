import os

import boto3
from dotenv import load_dotenv

load_dotenv()

TABLE_NAMES = {
    "landlords": "rental_landlords",
    "properties": "rental_properties",
    "tenants": "rental_tenants",
    "leases": "rental_leases",
    "payments": "rental_payments",
    "issues": "rental_issues",
    "consent_records": "rental_consent_records",
    "conversations": "rental_conversations",
}


def get_dynamodb():
    endpoint = os.environ.get("DYNAMODB_ENDPOINT") or None
    session = boto3.Session(
        profile_name=os.environ.get("AWS_PROFILE"),
        region_name=os.environ.get("AWS_REGION_NAME", "us-east-1"),
    )
    kwargs = {}
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    return session.resource("dynamodb", **kwargs)


def get_table(name: str):
    return get_dynamodb().Table(TABLE_NAMES[name])


def paginated_query(table, **kwargs) -> list:
    """DynamoDB query that follows LastEvaluatedKey until all pages are fetched."""
    items = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return items
