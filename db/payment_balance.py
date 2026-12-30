"""Shared balance calculation for a lease and rental period."""
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class RentBalance:
    expected: int
    received: int

    @property
    def outstanding(self) -> int:
        return max(0, self.expected - self.received)


def calculate_balance(canon: int, payments: Iterable[dict]) -> RentBalance:
    """A paid record is a received installment, not necessarily a settled month."""
    received = sum(
        int(payment.get("amount", 0))
        for payment in payments
        if payment.get("status") == "paid"
    )
    return RentBalance(expected=canon, received=received)


def get_rent_balance(lease: dict, period: str) -> RentBalance:
    from boto3.dynamodb.conditions import Key
    from db.client import get_table, paginated_query

    payments = paginated_query(
        get_table("payments"),
        IndexName="leaseId-period-index",
        KeyConditionExpression=Key("leaseId").eq(lease["leaseId"]) & Key("period").eq(period),
    )
    return calculate_balance(int(lease.get("canon", 0)), payments)
