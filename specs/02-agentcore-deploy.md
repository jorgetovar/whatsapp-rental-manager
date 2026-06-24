# Phase 2 — Deploy to AWS: Lambda + AgentCore Runtime + EventBridge (🔜 Next)

Move from a local `python3 main.py` process to a fully serverless AWS deployment.
No EC2. Pay-per-use. Production-grade isolation via AgentCore microVMs.

---

## Target architecture

```
Telegram webhook → API Gateway → Lambda (bridge)
                                      │
                                      ▼
                               AgentCore Runtime
                               (Strands Agent + Claude)
                                      │
                                   DynamoDB

EventBridge Scheduler
    ├── rent-due-reminder    → Lambda  (8:00am America/Bogota daily)
    ├── late-payment-alert   → Lambda  (8:05am daily)
    └── monthly-summary      → Lambda  (9:00am, 1st of month)
```

---

## Cost (low volume dogfooding)

| Service | Free tier | Estimated cost |
|---------|-----------|----------------|
| Lambda | 1M requests/month free forever | ~$0 |
| API Gateway | 1M calls/month free (12 months) | ~$0 |
| AgentCore Runtime | Pay per session-second | Low — only billed during active agent calls |
| DynamoDB | 25 GB + 25 WCU/RCU free forever | ~$0 |
| EventBridge Scheduler | 14M invocations/month free | ~$0 |
| Bedrock (Claude) | Pay per token | Main cost — ~$0.003/1K input tokens |

**Main cost is Bedrock model tokens** — the rest is effectively free at low volume.

---

## M1 — Switch Telegram from polling to webhook

Currently `python-telegram-bot` polls Telegram every few seconds. In production, Telegram calls your Lambda instead (webhook mode).

### Changes to `bridge/telegram_adapter.py`

```python
# New Lambda handler (replaces run_polling())
def lambda_handler(event, context):
    body = json.loads(event["body"])
    update = Update.de_json(body, bot)
    # process update — same handle_message logic
    return {"statusCode": 200, "body": "ok"}
```

### Register the webhook (one-time)
```bash
curl "https://api.telegram.org/bot<TOKEN>/setWebhook?url=https://<api-gw-id>.execute-api.us-east-1.amazonaws.com/prod/telegram"
```

### Local dev
Keep polling mode for local development (`python3 main.py`).
Use an env var `DEPLOYMENT=local` to switch between polling and webhook handler.

---

## M2 — AgentCore Runtime deployment

Wrap `agent/agent.py` in an AgentCore Runtime handler. The bridge Lambda invokes the Runtime per message instead of calling the agent directly.

### Benefits
- **microVM isolation** — each session runs in an isolated environment
- **Managed Memory** — conversation history persists across restarts, namespaced by `landlord:{phone}`
- **AgentCore Identity** — carries `role + landlordId` as trusted session context
- **Observability** — traces to CloudTrail + CloudWatch automatically

### Runtime handler (new file: `agent/runtime_handler.py`)
```python
from strands_agentcore import AgentCoreHandler
from agent.agent import create_agent

handler = AgentCoreHandler(agent=create_agent())
```

### Bridge Lambda invocation
```python
agentcore_client.invoke_runtime(
    agentRuntimeId=RUNTIME_ID,
    sessionId=f"{landlord_id}:{user_id}",
    payload={"message": text, "callerContext": caller.model_dump()},
)
```

---

## M3 — EventBridge Scheduler (replace APScheduler)

Each reminder job becomes a standalone Lambda. APScheduler is removed entirely.

### Lambda handlers (from `agent/reminders.py`)
- `reminders/rent_due.py` → `lambda_handler` calls `job_rent_due_reminder()`
- `reminders/late_payment.py` → calls `job_late_payment_alert()`
- `reminders/monthly_summary.py` → calls `job_monthly_summary()`

### EventBridge rules
```
cron(0 13 * * ? *)    → rent-due-reminder Lambda     (8:00am Bogota = 13:00 UTC)
cron(5 13 * * ? *)    → late-payment-alert Lambda    (8:05am Bogota)
cron(0 14 1 * ? *)    → monthly-summary Lambda       (9:00am Bogota, 1st of month)
```

---

## Deployment tooling

Use **AWS SAM** (Serverless Application Model) — minimal config, deploys Lambda + API Gateway + EventBridge in one command.

```bash
sam build
sam deploy --profile default-c1 --region us-east-1
```

New files needed:
- `template.yaml` — SAM template defining all Lambda functions + triggers
- `reminders/rent_due.py`, `reminders/late_payment.py`, `reminders/monthly_summary.py`
- `agent/runtime_handler.py` — AgentCore Runtime entry point

---

## Security checklist before deploying

- [ ] Verify Telegram webhook signature on every request (X-Telegram-Bot-Api-Secret-Token)
- [ ] Lambda execution roles scoped to specific DynamoDB tables (no wildcards)
- [ ] Secrets (Telegram token, etc.) in AWS Secrets Manager — not env vars
- [ ] AgentCore Runtime session context not user-modifiable
