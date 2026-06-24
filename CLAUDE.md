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

## Stack

- **Agent:** Strands Agents SDK + Amazon Bedrock (Claude)
- **Database:** DynamoDB (AWS, profile `default-c1`)
- **Channel:** Telegram (dogfooding) → WhatsApp (production)
- **Reminders:** APScheduler (in-process) → EventBridge (production)
