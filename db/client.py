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
}


def get_dynamodb():
    endpoint = os.environ.get("DYNAMODB_ENDPOINT") or None
    profile = os.environ.get("AWS_PROFILE", "default-c1")
    session = boto3.Session(
        profile_name=profile,
        region_name=os.environ.get("AWS_REGION", "us-east-1"),
    )
    kwargs = {}
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    return session.resource("dynamodb", **kwargs)


def get_table(name: str):
    return get_dynamodb().Table(TABLE_NAMES[name])
