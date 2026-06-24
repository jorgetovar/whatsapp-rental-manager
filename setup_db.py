"""Create all DynamoDB tables for the rental manager."""
import argparse
import logging
import os

import boto3
from botocore.exceptions import ClientError
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

TABLES = [
    {
        "TableName": "rental_landlords",
        "KeySchema": [{"AttributeName": "landlordId", "KeyType": "HASH"}],
        "AttributeDefinitions": [{"AttributeName": "landlordId", "AttributeType": "S"}],
    },
    {
        "TableName": "rental_properties",
        "KeySchema": [{"AttributeName": "propertyId", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "propertyId", "AttributeType": "S"},
            {"AttributeName": "landlordId", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "landlordId-index",
                "KeySchema": [{"AttributeName": "landlordId", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
    {
        "TableName": "rental_tenants",
        "KeySchema": [
            {"AttributeName": "landlordId", "KeyType": "HASH"},
            {"AttributeName": "tenantPhone", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "landlordId", "AttributeType": "S"},
            {"AttributeName": "tenantPhone", "AttributeType": "S"},
        ],
    },
    {
        "TableName": "rental_leases",
        "KeySchema": [{"AttributeName": "leaseId", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "leaseId", "AttributeType": "S"},
            {"AttributeName": "landlordId", "AttributeType": "S"},
            {"AttributeName": "tenantPhone", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "landlordId-index",
                "KeySchema": [{"AttributeName": "landlordId", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "tenantPhone-index",
                "KeySchema": [
                    {"AttributeName": "tenantPhone", "KeyType": "HASH"},
                    {"AttributeName": "landlordId", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
    },
    {
        "TableName": "rental_payments",
        "KeySchema": [{"AttributeName": "paymentId", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "paymentId", "AttributeType": "S"},
            {"AttributeName": "leaseId", "AttributeType": "S"},
            {"AttributeName": "period", "AttributeType": "S"},
            {"AttributeName": "landlordId", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "leaseId-period-index",
                "KeySchema": [
                    {"AttributeName": "leaseId", "KeyType": "HASH"},
                    {"AttributeName": "period", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "landlordId-period-index",
                "KeySchema": [
                    {"AttributeName": "landlordId", "KeyType": "HASH"},
                    {"AttributeName": "period", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
    },
    {
        "TableName": "rental_issues",
        "KeySchema": [{"AttributeName": "issueId", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "issueId", "AttributeType": "S"},
            {"AttributeName": "landlordId", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "landlordId-index",
                "KeySchema": [{"AttributeName": "landlordId", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
    {
        "TableName": "rental_conversations",
        "KeySchema": [{"AttributeName": "chatId", "KeyType": "HASH"}],
        "AttributeDefinitions": [{"AttributeName": "chatId", "AttributeType": "S"}],
        "ttl_attribute": "ttl",
    },
    {
        "TableName": "rental_consent_records",
        "KeySchema": [{"AttributeName": "consentId", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "consentId", "AttributeType": "S"},
            {"AttributeName": "subjectPhone", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "subjectPhone-index",
                "KeySchema": [{"AttributeName": "subjectPhone", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
]


def get_dynamodb_client():
    endpoint = os.environ.get("DYNAMODB_ENDPOINT") or None
    profile = os.environ.get("AWS_PROFILE", "default-c1")
    session = boto3.Session(
        profile_name=profile,
        region_name=os.environ.get("AWS_REGION", "us-east-1"),
    )
    kwargs = {}
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    return session.client("dynamodb", **kwargs)


def delete_table(client, table_name: str):
    try:
        client.delete_table(TableName=table_name)
        waiter = client.get_waiter("table_not_exists")
        waiter.wait(TableName=table_name)
        print(f"Deleted: {table_name}")
    except ClientError as e:
        if e.response["Error"]["Code"] == "ResourceNotFoundException":
            pass
        else:
            raise


def create_table(client, definition: dict):
    table_name = definition["TableName"]
    params = {
        "TableName": table_name,
        "KeySchema": definition["KeySchema"],
        "AttributeDefinitions": definition["AttributeDefinitions"],
        "BillingMode": "PAY_PER_REQUEST",
    }
    if "GlobalSecondaryIndexes" in definition:
        params["GlobalSecondaryIndexes"] = definition["GlobalSecondaryIndexes"]

    created = False
    try:
        client.create_table(**params)
        waiter = client.get_waiter("table_exists")
        waiter.wait(TableName=table_name)
        print(f"Created: {table_name}")
        created = True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ResourceInUseException":
            print(f"Skipped (already exists): {table_name}")
        else:
            raise

    if created and "ttl_attribute" in definition:
        client.update_time_to_live(
            TableName=table_name,
            TimeToLiveSpecification={"Enabled": True, "AttributeName": definition["ttl_attribute"]},
        )
        print(f"TTL enabled on {table_name}.{definition['ttl_attribute']}")


def main():
    parser = argparse.ArgumentParser(description="Set up DynamoDB tables")
    parser.add_argument("--delete-first", action="store_true", help="Drop tables before creating")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)
    client = get_dynamodb_client()

    if args.delete_first:
        for table_def in TABLES:
            delete_table(client, table_def["TableName"])

    for table_def in TABLES:
        create_table(client, table_def)


if __name__ == "__main__":
    main()
