"""Check that chat tools and scheduled reminders use the shared balance."""
from unittest.mock import Mock

from agent import reminders
from agent.tools import landlord, renter
from db.payment_balance import RentBalance

LEASE = {
    "leaseId": "lease-1",
    "landlordId": "owner-1",
    "propertyId": "property-1",
    "tenantPhone": "+573000000000",
    "canon": 1_000_000,
    "dueDay": 5,
    "status": "active",
}
PARTIAL = RentBalance(expected=1_000_000, received=200_000)


def test_landlord_partial_payment(monkeypatch):
    monkeypatch.setattr(landlord, "CURRENT_CONTEXT", {"role": "landlord", "landlordId": "owner-1"})
    monkeypatch.setattr(landlord, "_get_active_leases", lambda _: [LEASE])
    monkeypatch.setattr(landlord, "_get_tenant_name", lambda *_: "Juan")
    monkeypatch.setattr(landlord, "_get_property_alias", lambda _: "Apto 2")
    monkeypatch.setattr(landlord, "get_rent_balance", lambda *_: PARTIAL)
    assert "$800.000" in landlord.who_owes("2026-06")
    summary = landlord.monthly_summary("2026-06")
    assert "Recaudado: $200.000 de $1.000.000" in summary
    assert "Pendiente total: $800.000" in summary
    assert "✅" not in summary


def test_renter_partial_payment(monkeypatch):
    monkeypatch.setattr(renter, "CURRENT_CONTEXT", {"role": "renter", "leaseId": "lease-1"})
    monkeypatch.setattr(renter, "_get_lease", lambda: LEASE)
    monkeypatch.setattr(renter, "_get_property_alias", lambda _: "Apto 2")
    monkeypatch.setattr(renter, "get_rent_balance", lambda *_: PARTIAL)
    message = renter.my_dues()
    assert "Recibido: $200.000" in message
    assert "Saldo pendiente: $800.000" in message
    assert "✅ Pagado" not in message


def test_partial_payment_triggers_reminders(monkeypatch):
    monkeypatch.setattr(reminders, "_get_all_active_leases", lambda: [LEASE])
    monkeypatch.setattr(reminders, "_get_tenant_name", lambda *_: "Juan")
    monkeypatch.setattr(reminders, "_get_property_alias", lambda _: "Apto 2")
    monkeypatch.setattr(reminders, "get_rent_balance", lambda *_: PARTIAL)
    table = Mock()
    table.get_item.return_value = {"Item": {"name": "Owner"}}
    monkeypatch.setattr(reminders, "get_table", lambda _: table)
    tenant_notification = Mock()
    landlord_notification = Mock()
    monkeypatch.setattr(reminders, "notify_tenant", tenant_notification)
    monkeypatch.setattr(reminders, "notify_landlord", landlord_notification)
    reminders.job_late_tenant_reminder(force=True)
    reminders.job_late_landlord_alert(force=True)
    assert "$800.000" in tenant_notification.call_args.args[2]
    assert "$800.000" in landlord_notification.call_args.args[1]


def test_monthly_notification_uses_actual_receipts(monkeypatch):
    table = Mock()
    table.scan.return_value = {"Items": [{"landlordId": "owner-1"}]}
    monkeypatch.setattr(reminders, "get_table", lambda _: table)
    monkeypatch.setattr(reminders, "paginated_query", lambda *_args, **_kwargs: [LEASE])
    monkeypatch.setattr(reminders, "get_rent_balance", lambda *_: PARTIAL)
    notification = Mock()
    monkeypatch.setattr(reminders, "notify_landlord", notification)
    reminders.job_monthly_summary(force=True)
    message = notification.call_args.args[1]
    assert "Recaudado: $200.000" in message
    assert "Pendiente: $800.000" in message
