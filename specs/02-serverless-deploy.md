# Phase 2 — Serverless Deploy: Lambda + EventBridge (✅ Done)

Move from `python3 main.py` (local process) to always-on AWS serverless.
No EC2. No AgentCore Runtime (added in Phase 5 when multi-tenant isolation is needed).
Data isolation is enforced at the tool layer — every query is scoped by `landlordId`.

---

## Why no AgentCore Runtime yet

- `landlordId` is resolved by the bridge from the verified phone number — never from model output
- Every DynamoDB query is scoped to `landlordId`
- Role guards on all tools block cross-role access at the code layer

AgentCore Runtime adds OS-level microVM isolation per session — worth adding in Phase 5
when many landlords run concurrently. Lambda is sufficient for dogfooding.

---

## Why no session history

Lambda is stateless. Persisting conversation history adds complexity and a sessions table with
little benefit for this app — users are expected to be explicit in each message. Each invocation
starts a fresh agent context.

---

## Architecture

```
Telegram → API Gateway → bridge/lambda_handler.py
                              ├── verify X-Telegram-Bot-Api-Secret-Token header
                              ├── role resolution (DynamoDB)
                              ├── Strands agent (Bedrock Claude)
                              └── send reply via bot.send_message

EventBridge Scheduler (America/Bogota)
    ├── late-tenant-reminder   → reminders/late_tenant.py    (8:00am daily)
    ├── late-landlord-alert    → reminders/late_landlord.py  (8:05am daily)
    └── monthly-summary        → reminders/monthly_summary.py (9:00am, 1st of month)
```

---

## Files added

```
template.yaml                       SAM stack — API GW + Lambda + EventBridge
samconfig.toml                      Deploy defaults (profile default-c1, us-east-1)
bridge/lambda_handler.py            Telegram webhook Lambda handler (stateless)
reminders/__init__.py               Makes reminders/ a Python package
reminders/late_tenant.py            EventBridge Lambda — tenant nudge
reminders/late_landlord.py          EventBridge Lambda — landlord alert
reminders/monthly_summary.py        EventBridge Lambda — monthly summary
```

---

## AWS credentials pattern

boto3 sessions use `os.environ.get("AWS_PROFILE")` with no default:
- **Locally:** `.env` sets `AWS_PROFILE=default-c1` → profile used
- **Lambda:** `AWS_PROFILE` absent → boto3 uses the IAM execution role

Never set `AWS_PROFILE` as a Lambda environment variable.

---

## Deployment

```bash
# Store bot token in Secrets Manager (one-time)
aws secretsmanager create-secret --profile default-c1 --region us-east-1 \
  --name miarriendobot/telegram \
  --secret-string '{"token":"<BOT_TOKEN>","webhook_secret":"<RANDOM_STRING>"}'

# Build and deploy
source .venv/bin/activate
sam build && sam deploy   # samconfig.toml supplies profile + region

# Register Telegram webhook (one-time after deploy)
# Use the WebhookUrl from SAM outputs
curl "https://api.telegram.org/bot<TOKEN>/setWebhook?url=<WebhookUrl>&secret_token=<webhook_secret>"

# Hot-deploy code changes (~10s)
sam sync --stack-name miarriendobot --profile default-c1 --region us-east-1 --watch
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

- Telegram webhook secret validated on every request (`X-Telegram-Bot-Api-Secret-Token` compared directly — not HMAC)
- Bot token stored in AWS Secrets Manager, injected via `{{resolve:secretsmanager:...}}`
- Lambda execution roles scoped to specific DynamoDB tables only
