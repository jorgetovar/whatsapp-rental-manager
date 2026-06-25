"""Unit tests for role resolution logic (DynamoDB calls are mocked)."""
from unittest.mock import MagicMock, patch

from bridge.role_resolver import resolve_caller_sync


PHONE = "+573001234567"
OTHER_LANDLORD = "+573009999999"


def _make_table(get_item_result=None, query_items=None):
    """Return a mock DynamoDB Table object."""
    table = MagicMock()
    table.get_item.return_value = {"Item": get_item_result} if get_item_result else {}
    table.query.return_value = {"Items": query_items or []}
    return table


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_registered_landlord():
    """A number registered in the landlords table resolves to role=landlord."""
    landlord_table = _make_table(get_item_result={"landlordId": PHONE, "name": "Jorge"})
    lease_table = _make_table(query_items=[])

    def fake_get_table(name):
        return landlord_table if name == "landlords" else lease_table

    with patch("bridge.role_resolver.get_table", side_effect=fake_get_table):
        contexts = resolve_caller_sync(PHONE)

    assert len(contexts) == 1
    assert contexts[0].role == "landlord"
    assert contexts[0].landlordId == PHONE


def test_renter_resolves_active_lease():
    """A phone with an active lease resolves to role=renter (landlordId from the lease)."""
    landlord_table = _make_table()  # not a landlord
    lease_item = {
        "leaseId": "lease-abc",
        "landlordId": OTHER_LANDLORD,
        "tenantPhone": PHONE,
        "status": "active",
    }
    lease_table = _make_table(query_items=[lease_item])

    def fake_get_table(name):
        return landlord_table if name == "landlords" else lease_table

    with patch("bridge.role_resolver.get_table", side_effect=fake_get_table):
        contexts = resolve_caller_sync(PHONE)

    assert len(contexts) == 1
    assert contexts[0].role == "renter"
    assert contexts[0].landlordId == OTHER_LANDLORD
    assert contexts[0].tenantPhone == PHONE


def test_terminated_lease_ignored():
    """A terminated lease must NOT produce a renter context."""
    landlord_table = _make_table()
    lease_item = {
        "leaseId": "lease-old",
        "landlordId": OTHER_LANDLORD,
        "tenantPhone": PHONE,
        "status": "terminated",
    }
    lease_table = _make_table(query_items=[lease_item])

    def fake_get_table(name):
        return landlord_table if name == "landlords" else lease_table

    with patch("bridge.role_resolver.get_table", side_effect=fake_get_table):
        contexts = resolve_caller_sync(PHONE)

    # Unknown number → default new-landlord context for onboarding
    assert len(contexts) == 1
    assert contexts[0].role == "landlord"
    assert contexts[0].landlordId == PHONE


def test_unknown_number_defaults_to_landlord():
    """An unrecognised number defaults to role=landlord (triggers onboarding)."""
    landlord_table = _make_table()
    lease_table = _make_table(query_items=[])

    def fake_get_table(name):
        return landlord_table if name == "landlords" else lease_table

    with patch("bridge.role_resolver.get_table", side_effect=fake_get_table):
        contexts = resolve_caller_sync(PHONE)

    assert len(contexts) == 1
    assert contexts[0].role == "landlord"
    assert contexts[0].landlordId == PHONE


def test_both_landlord_and_renter():
    """A number that is both a registered landlord and a renter gets two contexts."""
    landlord_table = _make_table(get_item_result={"landlordId": PHONE, "name": "Jorge"})
    lease_item = {
        "leaseId": "lease-xyz",
        "landlordId": OTHER_LANDLORD,
        "tenantPhone": PHONE,
        "status": "active",
    }
    lease_table = _make_table(query_items=[lease_item])

    def fake_get_table(name):
        return landlord_table if name == "landlords" else lease_table

    with patch("bridge.role_resolver.get_table", side_effect=fake_get_table):
        contexts = resolve_caller_sync(PHONE)

    roles = [c.role for c in contexts]
    assert "landlord" in roles
    assert "renter" in roles
    assert len(contexts) == 2
