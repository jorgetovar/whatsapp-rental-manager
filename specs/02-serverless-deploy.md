# Phase 2 — Serverless Deploy: Lambda + EventBridge (🔜 Next)

Move from `python3 main.py` (local process) to always-on AWS serverless.
No EC2. No AgentCore Runtime (added in Phase 5 when multi-tenant isolation at OS level is needed).
Data isolation is already enforced at the tool layer — every query is scoped by `landlordId`.

---

## Why no AgentCore Runtime yet

Data separation is already safe without it:
- `landlordId` is resolved by the bridge from the verified phone number — never from model output
- Every DynamoDB query is scoped to `landlordId`
- Role guards on all tools block cross-role access at the code layer

AgentCore Runtime adds OS-level microVM isolation per session — worth adding in Phase 5
when many landlords run concurrently. For Phase 2 dogfooding, Lambda is sufficient.

---

## Target architecture

```
Telegram webhook → API Gateway → bridge/lambda_handler.py
                                      ├── role resolution (DynamoDB)
                                      ├── load session history (DynamoDB sessions table)
                                      ├── Strands agent (runs inside Lambda)
                                      └── save session history (DynamoDB)

EventBridge Scheduler (America/Bogota)
    ├── late-tenant-reminder  → reminders/late_tenant.py   (8:00am daily)
    ├── late-landlord-alert   → reminders/late_landlord.py (8:05am daily)
    └── monthly-summary       → reminders/monthly_summary.py (9:00am, 1st of month)
```

---

## New files

```
template.yaml                      SAM template — all Lambda + API GW + EventBridge
bridge/lambda_handler.py           Telegram webhook Lambda handler
reminders/late_tenant.py           EventBridge Lambda — tenant nudge
reminders/late_landlord.py         EventBridge Lambda — landlord alert
reminders/monthly_summary.py       EventBridge Lambda — monthly summary
```

## Modified files

```
bridge/telegram_adapter.py         Add webhook mode (env var DEPLOYMENT=lambda)
setup_db.py                        Add rental_sessions table
```

---

## Session history (conversation memory across Lambda invocations)

Lambda is stateless — agent conversation history must be persisted externally.

Table: `rental_sessions`
- PK: `sessionId` (`{landlordId}:{telegramUserId}`)
- `history`: serialized Strands message list (JSON)
- TTL: 24 hours (auto-expired by DynamoDB)

On each Lambda invocation:
1. Load history from `rental_sessions`
2. Pass to Strands agent
3. Save updated history back

---

## Deployment

```bash
sam build
sam deploy --profile default-c1 --region us-east-1 --guided  # first time
sam deploy --profile default-c1 --region us-east-1           # subsequent
```

Register Telegram webhook (one-time after deploy):
```bash
curl "https://api.telegram.org/bot<TOKEN>/setWebhook?url=https://<api-gw-id>.execute-api.us-east-1.amazonaws.com/prod/telegram"
```

---

## Cost at low volume (dogfooding)

| Service | Free tier | Est. cost |
|---------|-----------|-----------|
| Lambda | 1M req/month free | ~$0 |
| API Gateway | 1M calls free (12 mo) | ~$0 |
| DynamoDB | 25GB + 25 WCU/RCU free | ~$0 |
| EventBridge | 14M invocations free | ~$0 |
| Bedrock (Claude) | Pay per token | Main cost |

---

## Security

- Validate Telegram webhook signature on every request (`X-Telegram-Bot-Api-Secret-Token`)
- Telegram bot token in AWS Secrets Manager (not env var)
- Lambda execution roles scoped to specific DynamoDB tables only
