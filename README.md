# WhatsApp Rental Manager — Basic Version

Asistente de gestión de arriendos para Colombia. Two-sided: arrendadores registran pagos e inmuebles; inquilinos consultan sus obligaciones. Canal: Telegram (para dogfooding); WhatsApp (producción).

---

## Architecture

```
Telegram ──► bridge/telegram_adapter.py
                │
                ▼
         bridge/role_resolver.py   ← phone → {role, landlordId, leaseId}
                │
                ▼
         agent/agent.py            ← Strands Agent + Claude (Bedrock)
                │
         ┌──────┴──────┐
         ▼             ▼
   tools/landlord   tools/renter
   tools/onboarding
                │
                ▼
           DynamoDB (AWS)

agent/reminders.py  ← APScheduler jobs (rent-due, late-payment, monthly summary)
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
├── main.py                    # Entry point: bot + scheduler
├── setup_db.py                # Create DynamoDB tables
├── dev_phone_map.json         # Telegram user_id → phone (dev only)
├── requirements.txt
├── .env.example
├── db/
│   ├── client.py              # DynamoDB connection (profile default-c1)
│   └── models.py              # Pydantic data models
├── bridge/
│   ├── role_resolver.py       # Phone → CallerContext
│   └── telegram_adapter.py   # Telegram bot handler
└── agent/
    ├── agent.py               # Strands Agent + system prompt
    ├── reminders.py           # APScheduler: rent-due, late, monthly
    └── tools/
        ├── onboarding.py      # accept_consent, save_landlord, add_property, add_tenant_lease
        ├── landlord.py        # log_payment, who_owes, monthly_summary, list_properties, log_expense
        └── renter.py          # my_dues, my_payment_history, report_issue, my_contract_info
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
| Late-payment alert | Daily 8am, day after `dueDay` (if unpaid) | Landlord |
| Monthly summary | 1st of month, 9am | Landlord |

---

## Milestones Implemented

- **M1** — Telegram bridge + Strands agent wired up
- **M2** — `log_payment` + DynamoDB storage
- **M3** — Landlord queries: `who_owes`, `monthly_summary`, `list_properties`
- **M3.5** — Role resolution + renter tools (`my_dues`, `my_payment_history`, `report_issue`)
- **M4** — Reminders (APScheduler; migrate to EventBridge for prod)

## Next Steps

- **M5** — Voice notes via Amazon Transcribe
- **M6** — Contract PDF upload → Bedrock Knowledge Base → RAG queries
- **WhatsApp** — Replace Telegram adapter with AWS End User Messaging Lambda once Meta approval is complete
- **AgentCore** — Deploy agent to AgentCore Runtime for microVM isolation + managed memory
