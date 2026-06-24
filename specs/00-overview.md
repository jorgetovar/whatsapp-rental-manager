# MiArriendoBot — Product Specs

A two-sided, chat-native assistant for Colombian landlords and renters.
Landlords log payments, track dues, manage properties, and get reminders.
Renters check what they owe, report issues, and query their contract.
Everything runs on AWS, text-only, Colombia-first.

**Stack:** Python · Strands Agents SDK · Amazon Bedrock (Claude) · DynamoDB · Telegram (dev) → WhatsApp (prod)

---

## Phases

| File | Phase | Status |
|------|-------|--------|
| [01-foundation.md](01-foundation.md) | Core agent — text-only, Telegram, DynamoDB | ✅ Done |
| [02-serverless-deploy.md](02-serverless-deploy.md) | Lambda bridge + EventBridge + SAM deploy | ✅ Done |
| [03-smart-reminders-email.md](03-smart-reminders-email.md) | Anniversary alerts + SES email notifications | ✅ Done (falta reporte anual) |
| [04-admin-payment-links.md](04-admin-payment-links.md) | Admin fee amounts + payment links per property | 🔜 Next |
| [05-whatsapp.md](05-whatsapp.md) | WhatsApp channel via AWS End User Messaging | 📋 Planned |
| [06-multi-tenant.md](06-multi-tenant.md) | Many landlords onboard, tenant payment profiles | 📋 Planned |
| [07-contract-rag.md](07-contract-rag.md) | Contract PDF upload + Bedrock Knowledge Base RAG | 📋 Planned |
| [nth.md](nth.md) | Nice to have — deferred features | — |

---

## Guiding principles

- **Text-only** — no voice notes or photos in scope
- **Colombia-only** — +57 assumed, COP assumed, Ley 1581 compliance required
- **Simple ledger first** — help landlords track rent, not become a bureau
- **Authorization at the data layer** — role never comes from model output
- **Channel-agnostic agent** — only the bridge adapter changes between Telegram and WhatsApp
- **Serverless** — Lambda + AgentCore, no EC2, pay-per-use
- **AWS profile:** `default-c1` for all infrastructure
