# WhatsApp Rental Manager — Spec & Roadmap

## What it is

A two-sided, chat-native assistant for Colombian landlords and renters.
Landlords log payments, track dues, and manage properties. Renters check what they owe, report issues, and query their contract. Everything is isolated per landlord.

**Stack:** Python · Strands Agents SDK · Amazon Bedrock (Claude) · DynamoDB · Telegram (dev) → WhatsApp (prod)

---

## Current state (implemented)

### Landlord capabilities
- Onboarding: consent (Ley 1581) → name → property → optional tenant
- Log a payment in natural language ("Juan pagó 800k")
- Query who owes for the current month
- Monthly summary: collected vs pending
- List all properties with occupancy status
- Log expenses (repair / tax / admin / other)
- Update tenant name or phone number
- Remove a tenant / terminate a lease (with confirmation)
- Tenant phone is optional — supports landlord-only ledger mode

### Renter capabilities
- Check dues and payment status for current month
- Full payment history by year
- Report an issue (notifies landlord)
- View contract info (canon, due day, dates)

### Automatic reminders (APScheduler — dev only)
- Day of `dueDay` at 8:00am → tenant rent-due reminder
- Day after `dueDay` at 8:05am → landlord late-payment alert (if unpaid)
- 1st of month at 9:00am → landlord monthly summary

### Security
- Role resolved from phone number at the bridge layer — never from model output
- All landlord tools enforce `role == landlord` check at the data layer
- All renter tools enforce `role == renter` check at the data layer
- Colombian +57 prefix auto-assumed on all phone inputs

### Infrastructure
- 7 DynamoDB tables with GSIs (PAY_PER_REQUEST)
- AWS profile `default-c1`, region `us-east-1`
- Telegram adapter with `dev_phone_map.json` for local identity resolution
- Bedrock inference profile: `us.anthropic.claude-sonnet-4-6`

---

## Known limitations / tech debt

| Item | Notes |
|------|-------|
| APScheduler in-process | Reminders stop if bot crashes. Replace with EventBridge Scheduler for prod. |
| Telegram phone identity | Telegram does not verify phone numbers — dev only. WhatsApp provides carrier-verified numbers. |
| No session persistence | Each bot restart loses conversation history (agent instances are in-memory). |
| Single region | No multi-region failover. Fine for MVP. |
| No input sanitization on aliases | Property aliases go straight to DynamoDB — low risk but worth validating. |

---

## Next steps

### M5 — EventBridge Scheduler (replace APScheduler)
Replace in-process APScheduler with AWS EventBridge Scheduler + Lambda.

```
EventBridge Scheduler (cron)
    ├── rent-due-reminder    → Lambda  (8:00am America/Bogota daily)
    ├── late-payment-alert   → Lambda  (8:05am America/Bogota daily)
    └── monthly-summary      → Lambda  (9:00am America/Bogota, 1st of month)
```

Each Lambda contains the same logic as `agent/reminders.py` jobs.
Reminders survive bot restarts and scale independently.

---

### M6 — Contract anniversary reminders
When a lease reaches its 1-year anniversary, rent must increase by IPC (Colombia). The app should:

- 30 days before anniversary → landlord alert: "El contrato del Apto 2 cumple un año el [date]. Recuerda ajustar el canon según el IPC vigente."
- On the anniversary date → reminder with suggested new canon based on stored `incrementBasis`
- Landlord confirms the new canon → `update_canon` tool updates the Lease and future payments
- Tenant notified of the new amount via a message

**Data needed:** `startDate` already stored on Lease. `incrementBasis` (default IPC) already stored.
**New job:** daily EventBridge check for leases with anniversary in 30 days.
**New tool:** `update_canon(property_alias, new_canon)` — updates Lease + notifies tenant.

---

### M7 — Contract RAG (Bedrock Knowledge Bases)
Renters ask natural language questions about their own contract.

```
Landlord uploads PDF → S3 → Parse Lambda (extract canon, dueDay, endDate)
    → pre-fill Lease fields
    → ingest into Bedrock Knowledge Base with metadata {landlordId, leaseId}

Renter: "¿cuál es el preaviso?" → retrieve tool with leaseId metadata filter
    → answer from their contract only
```

**Vector store:** Aurora Serverless v2 pgvector (cheaper at low scale) or OpenSearch Serverless.
**Security:** retrieval always filtered by `leaseId` — a renter can never reach another lease's contract.

---

### M9 — WhatsApp channel (AWS End User Messaging)

Replace the Telegram adapter with a production WhatsApp bridge.

```
WhatsApp → AWS End User Messaging (Social) → SNS → SQS (+DLQ)
    → Bridge Lambda (role resolution + agent invocation)
```

Key differences from Telegram:
- Phone number is **carrier-verified** by Meta — enables auto-grant trust
- Business-initiated messages (reminders) require approved utility templates
- Tenant opt-in flow required before first outbound message
- 24-hour free service window for user-initiated conversations

Steps:
1. Complete Meta business verification (multi-day)
2. Submit utility templates for reminders and tenant opt-in
3. Replace `bridge/telegram_adapter.py` with a Lambda handler for EUM events
4. Role resolver logic and all agent tools are unchanged

---

### M10 — AgentCore Runtime deployment
Move the Strands agent from local process to Amazon Bedrock AgentCore Runtime.

- microVM isolation per session (guards cross-tenant leaks)
- Managed memory namespaced by `landlord:{phone}`
- AgentCore Identity carries `role + landlordId` as trusted session context
- AgentCore Observability → CloudTrail + CloudWatch traces

Migration: wrap `agent/agent.py` in an AgentCore Runtime handler; bridge Lambda invokes Runtime via IAM SigV4 instead of calling the agent directly.

---

### Phase 2 — Multi-landlord + tenant profiles
- Many landlords onboard independently, each fully isolated
- Per-landlord tenant payment profile: `paymentsOnTime`, `paymentsLate`, `avgDaysLate`
- Consent at onboarding for data treatment
- Companion web app auth via Cognito → JWT

### Phase 3 — Shared reputation signal
- Cross-landlord derived score keyed by phone (separate store, no raw payments)
- Bureau/KYC integration via AgentCore Gateway (Datacrédito / TransUnion)
- SIC-registered data treatment policy required before launch
- Per-event consent: `bureau_check`, `share_signal`

---

## Nice to have (NTH — not in current scope)

These are deliberately deferred to keep the app text-only and simple.

| Feature | Why deferred |
|---------|-------------|
| Voice notes (Amazon Transcribe) | Adds infra complexity (S3, Transcribe). Text-only is sufficient for MVP. |
| Payment receipt photos (S3) | Landlords confirm payments verbally; photo storage adds cost and complexity. |
| Companion web app | Chat-first is the core UX. Web dashboard is Phase 2+. |

---

## Compliance notes (Colombia)

- **Ley 1581 de 2012** — consent recorded before any PII is stored (`ConsentRecord` table)
- **Habeas Data** — implement delete/supresión path before Phase 2
- **Ley 820 de 2003** — no cash-deposit feature (out of scope)
- Contracts contain PII (cédula, financials) → KMS encryption required for M8
- Phase 3 requires SIC registration — confirm with a Colombian abogado before launch

---

## Architecture diagram (target — M10)

```
WhatsApp ──► EUM (Social) ──► SNS ──► SQS ──► Bridge Lambda
                                                    │
                                          role resolution (DynamoDB)
                                                    │
                                          AgentCore Runtime
                                          (Strands Agent + Claude)
                                                    │
                              ┌─────────────────────┤
                              ▼                     ▼
                           DynamoDB              Bedrock KB
                        (payments,             (contracts RAG,
                        leases, etc.)          leaseId filtered)
                              │
                    EventBridge Scheduler
                    (reminders → Lambda)
```
