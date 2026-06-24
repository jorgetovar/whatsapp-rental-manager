# Phase 1 — Foundation (✅ Done)

Text-only, Telegram-first rental assistant. Core landlord and renter flows working against real DynamoDB.

---

## Landlord capabilities

- Onboarding: consent (Ley 1581) → name → property → optional tenant
- Log a payment in natural language ("Juan pagó 800k")
- Query who owes for the current month
- Monthly summary: total collected vs pending
- List all properties with occupancy status
- Log expenses (repair / tax / admin / other)
- Update tenant name or phone number
- Remove a tenant / terminate a lease (with confirmation)
- Tenant phone is optional — supports landlord-only ledger mode

## Renter capabilities

- Check dues and payment status for current month
- Full payment history by year
- Report an issue (notifies landlord)
- View contract info (canon, due day, start/end dates)

## Automatic reminders (APScheduler — dev only)

| Job | Trigger | Recipient |
|-----|---------|-----------|
| Rent-due reminder | Day of `dueDay` at 8:00am | Tenant |
| Late-payment alert | Day after `dueDay` at 8:05am (if unpaid) | Landlord |
| Monthly summary | 1st of month at 9:00am | Landlord |

## Security

- Role resolved from phone number at the bridge layer — never from model output
- All landlord tools enforce `role == landlord` at the data layer
- All renter tools enforce `role == renter` at the data layer
- Colombian +57 prefix auto-assumed on all phone inputs

## Infrastructure

- 7 DynamoDB tables with GSIs (PAY_PER_REQUEST)
- AWS profile `default-c1`, region `us-east-1`
- Bedrock inference profile: `us.anthropic.claude-sonnet-4-6`
- Telegram adapter with `dev_phone_map.json` for local identity resolution

## Known limitations (to fix in later phases)

| Item | Fix in |
|------|--------|
| APScheduler in-process — reminders stop if bot crashes | Phase 2 |
| No email notifications | Phase 2 |
| No contract anniversary / canon increase reminder | Phase 2 |
| Telegram doesn't verify phone numbers | Phase 4 (WhatsApp) |
| Agent conversation history lost on restart | Phase 4 (AgentCore Memory) |
