# WhatsApp Rental Manager — Basic Version

Asistente de gestión de arriendos para Colombia. Two-sided: arrendadores registran pagos e inmuebles; inquilinos consultan sus obligaciones. Canal: Telegram (para dogfooding); WhatsApp (producción).

---

## Architecture

```
User (Telegram)
      │
      ▼
API Gateway ──► Lambda: webhook
                    │
          ┌─────────┼──────────┐
          ▼         ▼          ▼
     DynamoDB    Bedrock    Telegram API
    (8 tables)  (Claude)   (send reply)
          ▲
          │
 EventBridge Scheduler
 (6 cron Lambdas)
          │
          ▼
   SES → landlord/tenant email
   (noreply@bacatacloud.com)
```

## Setup

### 1. Install dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure environment
```bash
cp .env.example .env
# Fill in:
#   TELEGRAM_BOT_TOKEN  — from BotFather
#   AWS_PROFILE         — default-c1 (already set as default)
#   AWS_REGION          — us-east-1 or your region
#   BEDROCK_MODEL_ID    — us.anthropic.claude-sonnet-4-5
```

### 3. Create DynamoDB tables
```bash
# Real AWS (uses profile default-c1)
python setup_db.py

# Or with DynamoDB Local
DYNAMODB_ENDPOINT=http://localhost:8000 python setup_db.py
```

### 4. Configure dev phone map
Edit `dev_phone_map.json` to map your Telegram user ID to a Colombian phone number:
```json
{
  "YOUR_TELEGRAM_USER_ID": "+573001234567"
}
```
Get your Telegram user ID by messaging `@userinfobot`.

### 5. Run
```bash
python main.py
```

---

## Project Structure

```
whatsapp-rental-manager/
├── main.py                    # Entry point: bot + scheduler (local dev)
├── setup_db.py                # Create DynamoDB tables
├── template.yaml              # SAM — all Lambdas + EventBridge schedules
├── dev_phone_map.json         # Telegram user_id → phone (dev only)
├── db/
│   ├── client.py              # DynamoDB connection (profile default-c1)
│   └── models.py              # Pydantic data models
├── bridge/
│   ├── lambda_handler.py      # Webhook Lambda entry point
│   ├── conversation_store.py  # Persist agent history in DynamoDB (24h TTL)
│   ├── role_resolver.py       # Phone → CallerContext
│   └── telegram_adapter.py   # Telegram bot handler
├── agent/
│   ├── agent.py               # Strands Agent + system prompt
│   ├── reminders.py           # Reminder job functions (local APScheduler + Lambda handlers)
│   ├── notifications.py       # send_telegram_to_chat + send_email (SES)
│   └── tools/
│       ├── onboarding.py      # accept_consent, save_landlord, add_property, add_tenant_lease
│       ├── landlord.py        # log_payment, who_owes, monthly_summary, list_properties, log_expense
│       └── renter.py          # my_dues, my_payment_history, report_issue, my_contract_info
└── reminders/                 # Lambda handlers for each EventBridge job
```

---

## Roles

| Role | Access |
|------|--------|
| **Landlord** | All properties, all payments, all tenants under their account |
| **Renter** | Only their own lease: dues, history, issues, contract info |

Role is resolved from the phone number via DynamoDB — never from model output.

---

## Reminders (automatic)

| Job | Trigger | Recipient |
|-----|---------|-----------|
| Rent-due reminder | Daily 8am, on `dueDay` | Tenant |
| Late-payment alert | Daily 8am, 5 days after `dueDay` (if unpaid) | Landlord |
| Monthly summary | 1st of month, 9am | Landlord |
| Contract anniversary | Daily, 30 days before annual renewal | Landlord |
| Admin fee reminder | Monthly, configurable day | Landlord |
| Annual income/expense report | Jan 1, 9:30am | Landlord |

---

## Notifications

Dual-channel: **Telegram** (instant) + **Email** (formal record).

- Landlord and tenant emails registered via bot command ("registra el correo de Diana")
- Email sent via Amazon SES from `noreply@bacatacloud.com` (SPF + DKIM verified)
- SES is in **production mode** — no recipient verification required

---

## Milestones Implemented

- **M1** — Telegram bridge + Strands agent wired up
- **M2** — `log_payment` + DynamoDB storage
- **M3** — Landlord queries: `who_owes`, `monthly_summary`, `list_properties`
- **M3.5** — Role resolution + renter tools (`my_dues`, `my_payment_history`, `report_issue`)
- **M4** — Reminders (APScheduler local / EventBridge in production)
- **M5** — Email notifications via SES + contract anniversary + admin fee reminders + annual report

## Next Steps

- **M6** — Voice notes via Amazon Transcribe
- **M7** — Contract PDF upload → Bedrock Knowledge Base → RAG queries
- **WhatsApp** — Replace Telegram adapter with AWS End User Messaging Lambda once Meta approval is complete
- **AgentCore** — Deploy agent to AgentCore Runtime for microVM isolation + managed memory
