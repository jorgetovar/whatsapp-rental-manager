# Phase 2 — Smart Reminders & Email Notifications (🔜 Next)

Replace in-process APScheduler with production-grade EventBridge Scheduler, add contract anniversary alerts, and introduce email as a second notification channel via Amazon SES.

---

## M1 — EventBridge Scheduler (replace APScheduler)

**Problem:** APScheduler runs inside the bot process. If the bot crashes or restarts, all reminders stop silently.

**Solution:** Each reminder job becomes a standalone Lambda triggered by EventBridge Scheduler.

```
EventBridge Scheduler (cron, timezone: America/Bogota)
    ├── rent-due-reminder    → Lambda  (8:00am daily)
    ├── late-payment-alert   → Lambda  (8:05am daily)
    ├── monthly-summary      → Lambda  (9:00am, 1st of month)
    └── anniversary-check    → Lambda  (9:00am daily)  ← new
```

**Migration:** `agent/reminders.py` job functions become Lambda handlers. The logic is identical — only the trigger mechanism changes. APScheduler is removed from `main.py`.

---

## M2 — Contract anniversary reminders

Colombian law (Ley 820) requires canon increases to follow IPC at each annual renewal. The app should alert proactively.

### Flow

1. Daily Lambda scans all active leases
2. Finds leases where `startDate` anniversary is within 30 days
3. Sends landlord a 30-day warning:
   > "El contrato del Apto 2 cumple un año el [date]. Recuerda ajustar el canon según el IPC vigente."
4. On the anniversary date, sends a reminder with the current canon:
   > "Hoy se cumple un año del contrato de Juan (Apto 2). Canon actual: $800.000. ¿Vas a actualizarlo?"
5. Landlord replies with new amount → `update_canon` tool saves it and notifies tenant

### New tool: `update_canon`

```python
update_canon(property_alias: str, new_canon: int) -> str
```

- Updates `canon` on the Lease record
- Notifies tenant: "Tu arrendador actualizó el canon del Apto 2 a $850.000 a partir del próximo mes."
- Logs the change with timestamp for audit trail

### Data model

No schema changes needed — `startDate` and `incrementBasis` already exist on `Lease`.

---

## M3 — Email notifications (Amazon SES)

Email is important for formal communication: lease renewals, canon increase notices, and year-end tax reports. WhatsApp/Telegram handle real-time; email handles records.

### When to send email

| Event | Channel |
|-------|---------|
| Rent-due / late reminders | Telegram/WhatsApp only (real-time) |
| Monthly summary | Telegram/WhatsApp + optional email copy |
| Contract anniversary warning (30 days) | Telegram/WhatsApp + email (formal record) |
| Canon increase notice to tenant | Telegram/WhatsApp + email (legal evidence) |
| Year-end income/expense report | Email only (PDF-style formatted body) |

### Implementation

- Landlord provides email during onboarding (already in `Landlord.email` field)
- Add `tenant_email` to `Tenant` model (optional, same as phone)
- Each reminder Lambda checks if email is set → calls `ses.send_email()` in addition to chat message
- SES sender: verified domain or single address (e.g. `notificaciones@rentaclara.co`)
- Start with SES sandbox → request production access once sending patterns are established

### New fields

```
Landlord.email        (already exists — ensure collected at onboarding)
Tenant.email          (new, optional)
```

### Year-end report

Triggered manually by landlord ("envíame el reporte del año") or automatically each January.

Content:
- Total income per property
- Total expenses per property (deductible flagged)
- Net income (for *declaración de renta*)
- Sent as a well-formatted HTML email

---

## Architecture

```
EventBridge Scheduler
    │
    ▼
Reminder Lambda
    ├── send Telegram/WhatsApp message    (bot token / EUM)
    └── send email via SES                (if email on file)
```

---

## Out of scope for this phase

- Email attachments / PDF generation (keep emails as formatted HTML)
- Email-based onboarding or replies
- SMS fallback
