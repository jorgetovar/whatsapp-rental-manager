# WhatsApp Rental Manager

## General

- Always use `python3` (never `python`)
- Virtual environment: `.venv/` — activate with `source .venv/bin/activate`
- Always use AWS profile `default-c1` for every AWS operation (CLI, boto3, CDK, etc.)
- Never use default AWS credentials or other profiles

## Running the app

```bash
source .venv/bin/activate
python3 main.py
```

## Database setup

```bash
python3 setup_db.py
```

## AWS credentials pattern

boto3 sessions must never hardcode a profile default. Always use:

```python
boto3.Session(
    profile_name=os.environ.get("AWS_PROFILE"),  # None in Lambda → IAM role
    region_name=os.environ.get("AWS_REGION_NAME", "us-east-1"),
)
```

- **Locally:** `.env` sets `AWS_PROFILE=default-c1` → profile is used
- **Lambda:** `AWS_PROFILE` is not set → boto3 uses the execution role automatically
- **Never** set `AWS_PROFILE` as a Lambda environment variable — it breaks credential resolution

## Deployment

```bash
# Full deploy
source .venv/bin/activate && sam build && sam deploy

# Watch mode (hot-deploys code changes in ~10s)
sam sync --stack-name miarriendobot --profile default-c1 --region us-east-1 --watch
```

## Stack

- **Agent:** Strands Agents SDK + Amazon Bedrock (Claude `us.anthropic.claude-sonnet-4-6`)
- **Database:** DynamoDB (AWS, profile `default-c1` locally, IAM role in Lambda)
- **Channel:** Telegram (current) → WhatsApp (production, Phase 5)
- **Reminders:** APScheduler (local dev) → EventBridge Scheduler (production)
