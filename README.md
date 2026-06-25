# WhatsApp Rental Manager [![CI](https://github.com/jorgetovar/whatsapp-rental-manager/actions/workflows/ci.yml/badge.svg)](https://github.com/jorgetovar/whatsapp-rental-manager/actions/workflows/ci.yml)

Managing rental properties in Colombia means tracking who paid, who still owes, when contracts hit their annual IPC-adjustment anniversary, and remembering the building admin fee — all over WhatsApp or phone calls. No existing app fits that workflow.

**MiArriendoBot** is a conversational rental assistant built on AWS + Claude. Landlords send natural-language messages; the bot registers payments, answers queries, and fires automatic reminders. Renters can check their own dues, payment history, and contract info through the same chat.

```
Tú:  Juan pagó 800k
Bot: ✅ Pago registrado:
     Inquilino: Juan — Apto 2
     Monto: $800.000 · Período: 2026-06 · Método: nequi

Tú:  ¿quién debe este mes?
Bot: 📋 Pendientes junio 2026:
     • Pedro (PH): $1.200.000
     • Ana (Apto 3): $950.000

Tú:  resumen del mes
Bot: 📊 Resumen 2026-06
     Pagaron:   ✅ Juan — Apto 2 ($800.000)
     Pendientes: ⏳ Pedro (PH) · ⏳ Ana (Apto 3)
     Recaudado: $800.000 de $2.950.000
```

![Bienvenida](docs/demo-welcome.png)

![Capacidades](docs/demo-capabilities.png)

![Multilenguaje y alcance](docs/demo-multilingual.png)

---

📐 **Engineering deep-dive & lessons:** [ARCHITECTURE.md](./ARCHITECTURE.md)

Key learnings inside:
- [AI agent design — system-prompt engineering, dynamic context injection, tool error handling](./ARCHITECTURE.md#5-the-ai-agent--how-it-works)
- [Conversation memory in Lambda — the sliding-window bug that broke production at turn 10](./ARCHITECTURE.md#7-conversation-memory-in-dynamodb)
- [AWS credential pattern that works both locally and in Lambda without branching](./ARCHITECTURE.md#13-aws-credentials--the-right-pattern)
- [Email deliverability — why Gmail-as-FROM silently fails, and the DKIM/DMARC fix](./ARCHITECTURE.md#11-email-deliverability--spf-dkim-dmarc)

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
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment
```bash
cp .env.example .env
# Fill in:
#   TELEGRAM_BOT_TOKEN  — from BotFather
#   AWS_PROFILE         — default-c1 (already set as default)
#   AWS_REGION          — us-east-1 or your region
#   BEDROCK_MODEL_ID    — us.anthropic.claude-sonnet-4-6
```

### 3. Create DynamoDB tables
```bash
# Real AWS (uses profile default-c1)
python3 setup_db.py

# Or with DynamoDB Local
DYNAMODB_ENDPOINT=http://localhost:8000 python3 setup_db.py
```

### 4. Configure dev phone map
Copy the example and map your Telegram user ID to a Colombian phone number:
```bash
cp dev_phone_map.example.json dev_phone_map.json
# Edit dev_phone_map.json:
# { "YOUR_TELEGRAM_USER_ID": "+573001234567" }
```
Get your Telegram user ID by messaging `@userinfobot`.

### 5. Run
```bash
python3 main.py
```

---

## Project Structure

```
whatsapp-rental-manager/
├── main.py                    # Entry point: bot + scheduler (local dev)
├── setup_db.py                # Create DynamoDB tables
├── template.yaml              # SAM — all Lambdas + EventBridge schedules
├── dev_phone_map.example.json # Telegram user_id → phone (dev only; copy to dev_phone_map.json)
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
├── reminders/                 # Lambda handlers for each EventBridge job
└── tests/                     # pytest suite — runs offline, no AWS calls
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

<details>
<summary>Development milestones</summary>

- **M1** — Telegram bridge + Strands agent wired up
- **M2** — `log_payment` + DynamoDB storage
- **M3** — Landlord queries: `who_owes`, `monthly_summary`, `list_properties`
- **M3.5** — Role resolution + renter tools (`my_dues`, `my_payment_history`, `report_issue`)
- **M4** — Reminders (APScheduler local / EventBridge in production)
- **M5** — Email notifications via SES + contract anniversary + admin fee reminders + annual report

</details>

## Observability

CloudWatch alarms monitor Lambda error rates in production. If the webhook Lambda throws ≥ 3 errors in a 5-minute window the alarm fires and AWS notifies via email — catching silent failures before users notice.

![CloudWatch alarm email — miarriendobot-webhook-errors](docs/observability.png)

---

## Next Steps

- **M6** — Voice notes via Amazon Transcribe
- **M7** — Contract PDF upload → Bedrock Knowledge Base → RAG queries
- **WhatsApp** — Replace Telegram adapter with AWS End User Messaging Lambda once Meta approval is complete
- **AgentCore** — Deploy agent to AgentCore Runtime for microVM isolation + managed memory

---

## License

MIT — see [LICENSE](./LICENSE).
