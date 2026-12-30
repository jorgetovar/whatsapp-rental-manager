"""Role authorization: backend guards + tool filtering by authenticated role."""
from unittest.mock import Mock

from agent.agent import (
    LANDLORD_TOOLS,
    RENTER_TOOLS,
    SHARED_TOOLS,
    tools_for_role,
)
from agent.tools import onboarding


DENIED = "Esta función solo está disponible para arrendadores."


def _tool_name(tool) -> str:
    return getattr(tool, "__name__", str(tool))


def test_renter_cannot_save_landlord(monkeypatch):
    monkeypatch.setattr(
        onboarding,
        "CURRENT_CONTEXT",
        {"role": "renter", "landlordId": "owner-1", "tenantPhone": "+573001111111"},
    )
    table = Mock()
    monkeypatch.setattr(onboarding, "get_table", lambda _: table)

    result = onboarding.save_landlord("Hacker Name", email="evil@example.com")

    assert result == DENIED
    table.put_item.assert_not_called()


def test_renter_cannot_add_property(monkeypatch):
    monkeypatch.setattr(
        onboarding,
        "CURRENT_CONTEXT",
        {"role": "renter", "landlordId": "owner-1", "tenantPhone": "+573001111111"},
    )
    table = Mock()
    monkeypatch.setattr(onboarding, "get_table", lambda _: table)

    result = onboarding.add_property("Apto Hack", canon=500_000)

    assert result == DENIED
    table.put_item.assert_not_called()


def test_renter_cannot_add_tenant_lease(monkeypatch):
    monkeypatch.setattr(
        onboarding,
        "CURRENT_CONTEXT",
        {"role": "renter", "landlordId": "owner-1", "tenantPhone": "+573001111111"},
    )
    table = Mock()
    monkeypatch.setattr(onboarding, "get_table", lambda _: table)
    monkeypatch.setattr(onboarding, "paginated_query", lambda *_a, **_k: [])

    result = onboarding.add_tenant_lease(
        property_id="Apto 2",
        tenant_name="Fake",
        canon=800_000,
        due_day=5,
    )

    assert result == DENIED
    table.put_item.assert_not_called()


def test_renter_cannot_accept_consent(monkeypatch):
    monkeypatch.setattr(
        onboarding,
        "CURRENT_CONTEXT",
        {"role": "renter", "landlordId": "owner-1", "tenantPhone": "+573001111111"},
    )
    table = Mock()
    monkeypatch.setattr(onboarding, "get_table", lambda _: table)

    result = onboarding.accept_consent()

    assert result == DENIED
    table.put_item.assert_not_called()


def test_landlord_can_save_landlord(monkeypatch):
    monkeypatch.setattr(
        onboarding,
        "CURRENT_CONTEXT",
        {"role": "landlord", "landlordId": "+573009999999"},
    )
    table = Mock()
    monkeypatch.setattr(onboarding, "get_table", lambda _: table)

    result = onboarding.save_landlord("Ana Pérez", email="ana@example.com")

    assert result.startswith("✅ Arrendador registrado")
    table.put_item.assert_called_once()
    item = table.put_item.call_args.kwargs["Item"]
    assert item["landlordId"] == "+573009999999"
    assert item["name"] == "Ana Pérez"


def test_tools_for_renter_exclude_landlord_tools():
    exposed = tools_for_role("renter")
    names = {_tool_name(t) for t in exposed}

    assert set(exposed) == set(SHARED_TOOLS) | set(RENTER_TOOLS)
    assert set(exposed).isdisjoint(LANDLORD_TOOLS)
    assert "save_landlord" not in names
    assert "add_property" not in names
    assert "add_tenant_lease" not in names
    assert "log_payment" not in names


def test_tools_for_landlord_exclude_renter_tools():
    exposed = tools_for_role("landlord")
    names = {_tool_name(t) for t in exposed}

    assert set(exposed) == set(SHARED_TOOLS) | set(LANDLORD_TOOLS)
    assert set(exposed).isdisjoint(RENTER_TOOLS)
    assert "my_dues" not in names
    assert "save_landlord" in names
    assert "add_property" in names
    assert "add_tenant_lease" in names


def test_tools_for_unknown_role_are_landlord_only():
    # New / unrecognized callers default to landlord onboarding — never both sets.
    exposed = tools_for_role(None)
    assert set(exposed).isdisjoint(RENTER_TOOLS)
    assert "save_landlord" in {_tool_name(t) for t in exposed}
