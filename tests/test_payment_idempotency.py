"""log_payment must record each payment operation exactly once, even if the same message is retried."""
import pytest
from botocore.exceptions import ClientError

from agent.tools import landlord

LEASE = {
    "leaseId": "lease-1",
    "landlordId": "owner-1",
    "propertyId": "property-1",
    "tenantPhone": "+573000000000",
    "canon": 1_000_000,
    "dueDay": 5,
    "status": "active",
}
LEASE_2 = {**LEASE, "leaseId": "lease-2", "tenantPhone": "+573111111111"}


class FakePaymentsTable:
    """Minimal DynamoDB table that enforces attribute_not_exists(paymentId)."""

    def __init__(self):
        self.items: dict[str, dict] = {}

    def put_item(self, Item, ConditionExpression=None):
        if ConditionExpression == "attribute_not_exists(paymentId)" and Item["paymentId"] in self.items:
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "exists"}},
                "PutItem",
            )
        self.items[Item["paymentId"]] = Item

    def total(self) -> int:
        return sum(i["amount"] for i in self.items.values())


@pytest.fixture
def payments(monkeypatch):
    table = FakePaymentsTable()
    context = {"role": "landlord", "landlordId": "owner-1"}
    monkeypatch.setattr(landlord, "CURRENT_CONTEXT", context)
    monkeypatch.setattr(landlord, "get_table", lambda _: table)
    monkeypatch.setattr(
        landlord, "_find_lease_by_name_or_phone",
        lambda _lid, who: [LEASE_2] if who == "Maria" else [LEASE],
    )
    monkeypatch.setattr(landlord, "_get_tenant_name", lambda *_: "Juan")
    monkeypatch.setattr(landlord, "_get_property_alias", lambda _: "Apto 2")
    return table, context


def test_retried_message_is_recorded_once(payments):
    table, context = payments
    context["sourceMessageId"] = "telegram:42:1001"
    first = landlord.log_payment("Juan", 800_000, "2026-06")
    retry = landlord.log_payment("Juan", 800_000, "2026-06")
    assert len(table.items) == 1
    assert table.total() == 800_000
    assert "Pago registrado" in first
    assert "ya estaba registrado" in retry
    stored = next(iter(table.items.values()))
    assert stored["sourceMessageId"] == "telegram:42:1001"


def test_partial_payments_from_separate_messages_are_all_kept(payments):
    table, context = payments
    context["sourceMessageId"] = "telegram:42:1001"
    landlord.log_payment("Juan", 400_000, "2026-06")
    context["sourceMessageId"] = "telegram:42:1002"
    landlord.log_payment("Juan", 400_000, "2026-06")
    assert len(table.items) == 2
    assert table.total() == 800_000


def test_one_message_with_two_tenants_records_both(payments):
    table, context = payments
    context["sourceMessageId"] = "telegram:42:1003"
    landlord.log_payment("Juan", 800_000, "2026-06")
    landlord.log_payment("Maria", 800_000, "2026-06")
    assert len(table.items) == 2


def test_without_source_message_falls_back_to_unique_ids(payments):
    table, _ = payments
    landlord.log_payment("Juan", 800_000, "2026-06")
    landlord.log_payment("Juan", 800_000, "2026-06")
    assert len(table.items) == 2


def test_other_dynamodb_errors_still_raise(payments, monkeypatch):
    _, context = payments
    context["sourceMessageId"] = "telegram:42:1004"

    class Broken:
        def put_item(self, **_):
            raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "PutItem")

    monkeypatch.setattr(landlord, "get_table", lambda _: Broken())
    with pytest.raises(ClientError):
        landlord.log_payment("Juan", 800_000, "2026-06")
