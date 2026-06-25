# MiArriendoBot — Architecture & Engineering Deep Dive

A personal reference for understanding what we built, why each piece exists,
and the patterns that make it work. Read calmadamente ☕

---

## Table of Contents

1. [What Is This App?](#1-what-is-this-app)
2. [High-Level Architecture](#2-high-level-architecture)
3. [AWS Services Used — and Why](#3-aws-services-used--and-why)
4. [SAM Template Patterns](#4-sam-template-patterns)
5. [The AI Agent — How It Works](#5-the-ai-agent--how-it-works)
6. [Tool Design with Strands SDK](#6-tool-design-with-strands-sdk)
7. [Conversation Memory in DynamoDB](#7-conversation-memory-in-dynamodb)
8. [The Data Model](#8-the-data-model)
9. [Notification System — Telegram + Email](#9-notification-system--telegram--email)
10. [Reminder Jobs — Local vs Production](#10-reminder-jobs--local-vs-production)
11. [Email Deliverability — SPF, DKIM, DMARC](#11-email-deliverability--spf-dkim-dmarc)
12. [Security Patterns](#12-security-patterns)
13. [AWS Credentials — The Right Pattern](#13-aws-credentials--the-right-pattern)
14. [Key Engineering Lessons](#14-key-engineering-lessons)

---

## 1. What Is This App?

**MiArriendoBot** is a serverless AI assistant for Colombian landlords and tenants.
Users interact via **Telegram** (and eventually WhatsApp). The bot understands natural
language in Spanish and can:

- Register properties, tenants, and leases
- Log rent payments ("Juan pagó 800k")
- Show who owes this month
- Send automated reminders for late payments, contract anniversaries, admin fees
- Generate annual income/expense reports for *declaración de renta*

There is no web dashboard. The entire UX is a chat conversation.

---

## 2. High-Level Architecture

```
User (Telegram)
      │
      ▼
Telegram API ──POST──► API Gateway (REST)
                              │
                              ▼
                    Lambda: miarriendobot-webhook
                              │
                    ┌─────────┼──────────┐
                    ▼         ▼          ▼
               DynamoDB   Bedrock    Telegram API
             (8 tables)  (Claude)   (send reply)
                    ▲
                    │ read/write
                    │
          ┌─────────┴──────────────────────┐
          │  EventBridge Scheduler         │
          │  (6 cron Lambda functions)     │
          │                                │
          │  ► late-tenant (daily 8:00am)  │
          │  ► late-landlord (8:05am)      │
          │  ► admin-fee (8:15am)          │
          │  ► anniversary (9:10am)        │
          │  ► monthly-summary (1st, 9am)  │
          │  ► annual-report (Jan 1, 9:30) │
          └────────────────────────────────┘
                    │
                    ▼
              SES → landlord/tenant email
              (from noreply@bacatacloud.com)
```

**Key insight:** The webhook Lambda is synchronous (request/response). The reminder
Lambdas are fire-and-forget, triggered by EventBridge on a schedule.

---

## 3. AWS Services Used — and Why

### Amazon Bedrock
The LLM runtime. We use `us.anthropic.claude-sonnet-4-6` (cross-region inference
prefix `us.` routes to the lowest-latency US region automatically).

Why Bedrock over calling Anthropic's API directly?
- IAM-based auth — no API key to rotate or leak
- Same boto3 session pattern as every other AWS service
- Cross-region inference for higher throughput limits
- Stays within the AWS trust boundary (useful for compliance)

### AWS Lambda
Every unit of compute is a Lambda. No servers, no containers.

- **Webhook Lambda**: invoked on every Telegram message. Must respond in < 60s
  (configured in `template.yaml` via `Timeout: 60`).
- **Reminder Lambdas**: 6 separate functions, one per job. Each has the minimum
  IAM permissions it actually needs (principle of least privilege).

Why separate Lambdas per reminder instead of one Lambda with a job dispatcher?
- Independent IAM policies — `late-tenant` only needs to read tenants, not write
- Independent cold-start budgets and memory settings
- Independent retry/error behavior in EventBridge
- Easier to disable one reminder without touching others

### DynamoDB
NoSQL, fully managed, serverless-compatible. 8 tables:

| Table                    | PK                        | SK / notes                     |
|--------------------------|---------------------------|--------------------------------|
| rental_landlords         | landlordId (phone)        | —                              |
| rental_properties        | propertyId (UUID)         | GSI: landlordId-index          |
| rental_tenants           | landlordId (phone)        | SK: tenantPhone                |
| rental_leases            | leaseId (UUID)            | GSI: landlordId-index          |
| rental_payments          | paymentId (UUID)          | GSI: leaseId-period-index      |
| rental_issues            | issueId (UUID)            | GSI: landlordId-index          |
| rental_consent_records   | consentId (UUID)          | —                              |
| rental_conversations     | chatId (Telegram chat ID) | TTL: 24h                       |

The `conversations` table stores the agent's message history per chat with a 24-hour
TTL — conversations reset overnight automatically, no cleanup job needed.

### Amazon SES (Simple Email Service)
Sends transactional email. Key config:

- From address: `noreply@bacatacloud.com` (verified domain, not a Gmail address)
- Domain verified with SPF + DKIM records in Route 53
- Used for: reminders, monthly summaries, annual reports

### EventBridge Scheduler (ScheduleV2)
The production equivalent of APScheduler. In `template.yaml` each reminder function
declares its own schedule:

```yaml
Events:
  Schedule:
    Type: ScheduleV2
    Properties:
      ScheduleExpression: 'cron(0 13 * * ? *)'   # UTC
      ScheduleExpressionTimezone: America/Bogota  # converts to local time
```

Note: EventBridge cron uses UTC internally but `ScheduleExpressionTimezone` lets
you reason in local time. The `?` in the cron expression means "any day-of-week"
(required when day-of-month is specified, and vice versa — an EventBridge quirk).

### AWS Secrets Manager
Stores sensitive config: Telegram bot token, webhook secret, SES from-email.

In `template.yaml` they're resolved at deploy time using the dynamic reference syntax:

```yaml
TELEGRAM_BOT_TOKEN: !Sub '{{resolve:secretsmanager:miarriendobot/telegram:SecretString:token}}'
```

**Why this matters:** The secret value is baked into the Lambda environment variable
at deploy time. If you update the secret, you must redeploy (or update the Lambda
env var directly) for the new value to take effect.

### API Gateway
Receives POST requests from Telegram and forwards them to the webhook Lambda.
The endpoint URL is exported as a CloudFormation Output:

```yaml
Outputs:
  WebhookUrl:
    Value: !Sub 'https://${ServerlessRestApi}.execute-api.${AWS::Region}.amazonaws.com/Prod/telegram'
```

After deploy, you register this URL with Telegram's `setWebhook` API so Telegram
knows where to send updates.

### Route 53
Manages DNS for `bacatacloud.com`. We added 4 records to make SES email work:

- 1× TXT `_amazonses.bacatacloud.com` — domain ownership proof
- 3× CNAME `<token>._domainkey.bacatacloud.com` — DKIM signing keys

---

## 4. SAM Template Patterns

### Globals block
Avoids repeating common config across all functions:

```yaml
Globals:
  Function:
    Runtime: python3.12
    Timeout: 60
    MemorySize: 512
    Environment:
      Variables:
        BEDROCK_MODEL_ID: us.anthropic.claude-sonnet-4-6
        SES_FROM_EMAIL: !Sub '{{resolve:secretsmanager:...}}'
```

Any function can override a global by redeclaring it in its own `Properties` block.

### Shared IAM policy via !Ref
Instead of repeating the SES policy on every reminder function:

```yaml
SesPolicy:
  Type: AWS::IAM::ManagedPolicy
  Properties:
    PolicyDocument:
      Statement:
        - Effect: Allow
          Action: ses:SendEmail
          Resource: '*'

# Then in each function:
Policies:
  - !Ref SesPolicy
```

This is the SAM/CloudFormation way to DRY up IAM. The managed policy is created once
and attached to many functions.

### DynamoDBReadPolicy vs DynamoDBCrudPolicy
SAM provides policy templates so you don't write raw IAM JSON:

- `DynamoDBReadPolicy` — grants `GetItem`, `Query`, `Scan` only
- `DynamoDBCrudPolicy` — also grants `PutItem`, `UpdateItem`, `DeleteItem`

The webhook Lambda needs full CRUD (it writes payments, tenants, leases).
The reminder Lambdas only read — so they get `ReadPolicy`. Least privilege in practice.

---

## 5. The AI Agent — How It Works

The agent is built with **Strands Agents SDK**, Anthropic's open-source framework
for building tool-using agents on top of Bedrock.

### The request/response cycle

```
Telegram message arrives
        │
        ▼
lambda_handler.py
  1. Verify HMAC signature (security)
  2. Resolve caller identity (who sent this?)
  3. Load conversation history from DynamoDB
  4. Build system context (role + state)
  5. Call agent(user_message)
        │
        ▼
  Strands Agent loop:
    a. Send [system_prompt + history + user_message] → Bedrock
    b. Claude decides: reply OR call a tool
    c. If tool call → execute Python function → append result → loop back to (a)
    d. If text reply → done
        │
        ▼
  6. Save updated conversation history
  7. Send reply via Telegram API
```

### System prompt engineering

The system prompt (`SYSTEM_PROMPT` in `agent/agent.py`) is the most important piece
of the agent. It defines:

1. **Identity and tone** — Colombian Spanish, tuteo, professional but friendly
2. **Security rules** — never ask for identity verification (the phone number IS the identity)
3. **Onboarding flow** — exact script for new users, step by step
4. **Tool mapping** — "when user says X, call tool Y"
5. **Format rules** — no markdown tables (they break in Telegram), use bullet points

Key insight: **the system prompt is the UX**. There's no frontend code. A bad prompt
means a bad user experience. A good prompt means the LLM behaves like a well-trained
customer service agent.

### Dynamic context injection

Beyond the static system prompt, each request injects runtime state:

```python
def _build_user_context(caller: dict) -> str:
    # Returns something like:
    # "ESTADO DEL USUARIO:
    #  - Rol: ARRENDADOR — Jorge Tovar
    #  - Inmuebles activos: 2
    #  - Ya aceptó política de datos. NO repitas bienvenida."
```

This is appended to `SYSTEM_PROMPT` when creating the agent:

```python
agent = create_agent(extra_context=user_ctx)
```

Why inject context dynamically instead of putting it all in the system prompt?
Because the state changes (new properties, new tenants), and you want Claude to
always have the current picture without relying on conversation history alone.

---

## 6. Tool Design with Strands SDK

Tools are just Python functions decorated with `@tool`. Strands reads the
**docstring** and **type annotations** to generate the JSON Schema that gets sent
to Claude as the tool definition.

```python
@tool
def log_payment(
    tenant_name_or_phone: str,
    amount: int,
    period: str = "",
    method: str = "other",
) -> str:
    """Registra un pago recibido de un inquilino.
    Ej: tenant_name_or_phone='Juan', amount=800000.
    period en YYYY-MM (vacío = mes actual).
    method: nequi/daviplata/transfer/cash/other."""
    ...
```

Claude sees this as a callable function. When the user says "Juan pagó 800k hoy",
Claude infers: `log_payment(tenant_name_or_phone="Juan", amount=800000)`.

### The CURRENT_CONTEXT pattern

Tools need to know *who* is calling them (which landlord, which role). Lambda functions
are stateless and tools are module-level functions, so a global mutable dict is used
as a request-scoped context:

```python
# onboarding.py
CURRENT_CONTEXT: dict = {}

# lambda_handler.py — set before each agent call
CURRENT_CONTEXT.clear()
CURRENT_CONTEXT.update(caller.model_dump())

# any tool
def _landlord_id() -> str:
    return CURRENT_CONTEXT.get("landlordId", "")
```

This works because Lambda processes one request at a time per execution environment.
It's essentially a request-scoped global — safe in Lambda, would need threading
consideration in a multi-threaded server.

### Role-based access control in tools

Every landlord tool starts with:

```python
def _require_landlord() -> str | None:
    if CURRENT_CONTEXT.get("role") != "landlord":
        return "Esta función solo está disponible para arrendadores."
    return None

@tool
def who_owes(period: str = "") -> str:
    err = _require_landlord()
    if err:
        return err
    # ... rest of logic
```

The tool returns an error string instead of raising an exception. Claude receives
that string as the tool result and tells the user naturally: "Sorry, that's only
for landlords." No hard crash, no exposed stack trace.

---

## 7. Conversation Memory in DynamoDB

Lambda is stateless — each invocation starts fresh. To give Claude memory of the
conversation, history is persisted in DynamoDB between calls.

```python
# conversation_store.py

_MAX_MESSAGES = 20   # ~10 turns
_TTL_SECONDS = 86400  # 24h auto-expiry via DynamoDB TTL

def load_history(chat_id: str) -> list:
    item = get_table("conversations").get_item(Key={"chatId": chat_id})
    messages = json.loads(item.get("Item", {}).get("messages", "[]"))
    return _sanitize_messages(messages)

def save_history(chat_id: str, messages: list) -> None:
    trimmed = _sanitize_messages(_strip_metadata(messages)[-_MAX_MESSAGES:])
    get_table("conversations").put_item(Item={
        "chatId": chat_id,
        "messages": json.dumps(trimmed),
        "ttl": int(time.time()) + _TTL_SECONDS,
    })
```

The `messages` field is the raw Strands `agent.messages` list — the exact format
Bedrock's Converse API expects (alternating `user`/`assistant` turns).

**DynamoDB TTL**: setting a `ttl` attribute with a Unix epoch timestamp tells
DynamoDB to delete the item automatically after that time. No Lambda, no cron,
no cost — conversations just disappear after 24 hours.

**The trim (`[-_MAX_MESSAGES:]`)**: DynamoDB items have a 400KB size limit.
Keeping only the last 20 messages prevents hitting that limit while still giving
Claude enough context for a coherent conversation.

**History sanitization (`_sanitize_messages`)**: We shipped the sliding-window
history without this function. The bug showed up around turn 10 of a real conversation:
Bedrock started returning `ValidationException: Expected toolResult blocks immediately
after tool use`. The message window was cutting mid tool-call/result pair, leaving a
dangling `toolUse` at the start of the stored history. The agent would fail on every
subsequent message from that user until the 24-hour TTL cleared their history.

The fix — `_sanitize_messages` — enforces two invariants:

1. The first message must be a user message with at least one `text` block — not
   a bare `toolResult` orphaned by having its parent `toolUse` trimmed away.
2. Every assistant `toolUse` must be followed by a user message that covers all
   those IDs with `toolResult` blocks; otherwise the assistant message and
   everything after it is dropped.

Without this, a trimmed history causes `ValidationException: Expected toolResult
blocks` from Bedrock on the very next user message.

---

## 8. The Data Model

Models are defined with **Pydantic** (`db/models.py`). Pydantic validates types
and provides `.model_dump()` to convert to the plain dict DynamoDB expects.

```python
class Lease(BaseModel):
    leaseId: str          # UUID — primary key
    landlordId: str       # phone number of the landlord
    propertyId: str       # UUID → joins to Property
    tenantPhone: str      # phone number → joins to Tenant
    canon: int            # monthly rent in COP
    dueDay: int           # day of month payment is due
    startDate: str        # YYYY-MM-DD
    status: str = "active"
```

**Design decision — no foreign key joins:**
DynamoDB is not relational. Instead of joining, you denormalize:
- `leaseId` stores `canon` directly (even though `property.canon` also exists)
- `leaseId` stores `tenantPhone` directly (even though `tenant.tenantPhone` is the key)

This means you can fetch a lease and have everything you need to send reminders
without a second read. Trade-off: you must update both places when canon changes
(see `update_canon` tool — it updates both `leases` and `properties`).

**landlordId = phone number:**
There's no separate UUID for landlords. The phone number IS the primary key.
Simple, collision-resistant for Colombia's numbering plan, and the phone is already
available from the Telegram webhook.

---

## 9. Notification System — Telegram + Email

`agent/notifications.py` handles both channels with graceful fallback:

```python
def notify_landlord(landlord_id: str, text: str, subject: str = ""):
    landlord = get_table("landlords").get_item(Key={"landlordId": landlord_id})
    chat_id = landlord.get("telegramChatId", "")
    email = landlord.get("email", "")

    sent = False
    if chat_id:
        sent = send_telegram_to_chat(chat_id, text)
    if not sent:
        logger.info("REMINDER (no chatId) → landlord %s:\n%s", landlord_id, text)

    if email and subject:
        send_email(email, subject, text)
```

**The dual-channel pattern:**
1. Try Telegram first (instant, free, rich formatting)
2. If no `telegramChatId` (user never started the bot), log it
3. Always try email if address is on file (subject required — guards against spamming
   every log event with an email)

`telegramChatId` is stored the first time the user messages the bot:

```python
def _store_chat_id(caller: dict, chat_id: int):
    if caller.get("role") == "landlord":
        get_table("landlords").update_item(
            Key={"landlordId": caller["landlordId"]},
            UpdateExpression="SET telegramChatId = :c",
            ExpressionAttributeValues={":c": str(chat_id)},
        )
```

---

## 10. Reminder Jobs — Local vs Production

All reminder logic lives in `agent/reminders.py`. Each job function has a `force`
parameter:

```python
def job_late_tenant_reminder(force: bool = False):
    today = datetime.now(timezone.utc)
    for lease in _get_all_active_leases():
        due_day = int(lease.get("dueDay", 0))
        reminder_date = _due_date_this_month(due_day) + timedelta(days=5)

        if not force and today.date() != reminder_date.date():
            continue   # skip — not the right day
        ...
```

| Mode       | How triggered                              | Date check |
|------------|--------------------------------------------|------------|
| Local dev  | APScheduler, or `job_x(force=True)` in CLI | Bypassed   |
| Production | EventBridge Scheduler → Lambda             | Real date  |

**Why keep APScheduler locally?**
Running `python3 main.py` starts the scheduler — you get the same cron experience
locally without deploying. `force=True` lets you test any job at any time without
waiting for the right calendar date.

**Testing pattern:**
```bash
source .venv/bin/activate
AWS_PROFILE=default-c1 python3 -c "
from agent.reminders import job_late_tenant_reminder
job_late_tenant_reminder(force=True)
"
```

---

## 11. Email Deliverability — SPF, DKIM, DMARC

This is one of the most misunderstood areas of SES. Here's the full picture.

### Why Gmail-as-FROM breaks everything

When you send email via SES `From: jorgetovar621@gmail.com`:
1. The email originates from AWS IP space (e.g. `54.240.x.x`)
2. Gmail publishes an SPF record saying only Google's servers can send from `@gmail.com`
3. The receiving server checks: "Did this come from a Gmail server?" → No
4. Gmail's DMARC policy is `p=reject` — reject or quarantine it → **spam**

### The fix: use a domain you own

With `noreply@bacatacloud.com`:
1. You control `bacatacloud.com`'s DNS in Route 53
2. SES gives you a TXT record to prove ownership
3. SES gives you 3 CNAME records for DKIM signing
4. Emails sent via SES are signed with DKIM — receiving servers verify the signature
5. SPF passes because you authorized SES
6. DMARC passes because SPF + DKIM both align to your domain → **inbox**

### The DNS records we added

```
# Domain verification (proves you own bacatacloud.com)
_amazonses.bacatacloud.com  TXT  "CSXlMe2UNq9S7iMILhM2fbrJWUghGHuFi4J6MlBVi7k="

# DKIM signing keys (3 rotating keys for redundancy)
srflq2btmasr6m4xl7s4dvtp4a5cfqp6._domainkey.bacatacloud.com  CNAME  srflq2btmasr6m4xl7s4dvtp4a5cfqp6.dkim.amazonses.com
kyi73ff76qnpw7u4sclofgkzyox4gecc._domainkey.bacatacloud.com  CNAME  kyi73ff76qnpw7u4sclofgkzyox4gecc.dkim.amazonses.com
ffugmwhe6gz6wplzjoirccdeqvmlfjj3._domainkey.bacatacloud.com  CNAME  ffugmwhe6gz6wplzjoirccdeqvmlfjj3.dkim.amazonses.com
```

DKIM rotates keys periodically. Because these are CNAMEs pointing to `amazonses.com`,
AWS can rotate the underlying key without you touching Route 53.

### SES sandbox vs production

By default, SES accounts start in **sandbox mode** — can only send to verified
addresses, low sending limits. **This account is in production mode** (requested
via `aws sesv2 put-account-details --production-access-enabled`). Emails can be
sent to any address without prior verification.

To request production access on a new account:
```bash
AWS_PROFILE=default-c1 aws sesv2 put-account-details \
  --production-access-enabled \
  --mail-type TRANSACTIONAL \
  --website-url "https://your-site-or-linkedin" \
  --use-case-description "..." \
  --region us-east-1
```
AWS reviews the request and typically approves within 24 hours. Status visible at:
SES Console → Account dashboard, or `aws sesv2 get-account --query ProductionAccessEnabled`.

---

## 12. Security Patterns

### Webhook signature verification

Telegram lets you set a secret token when registering a webhook. Every request
from Telegram includes it in `X-Telegram-Bot-Api-Secret-Token`. We verify it
before processing:

```python
def _verify_signature(secret: str, header: str) -> bool:
    return hmac.compare_digest(secret, header or "")
```

`hmac.compare_digest` prevents timing attacks — it takes constant time regardless
of where the strings differ, so an attacker can't probe the secret byte-by-byte
by measuring response time.

### Identity by phone number — never ask the user

The system resolves who the user is from their phone number, which Telegram provides
reliably. The agent is explicitly told:

```
NUNCA pidas el número de celular, nombre completo u otro dato para verificar
identidad. El sistema ya identificó al usuario por su número de teléfono —
pedirlo permite suplantación de identidad.
```

If the agent asked "what's your phone number to verify your identity?", a bad actor
could just type someone else's number and gain access. The phone from the Telegram
session IS the identity — asking for it again is a vulnerability.

### Never expose internal IDs

```
NUNCA muestres el ID interno (leaseId, propertyId) a los usuarios, solo los alias.
```

Internal UUIDs are implementation details. Exposing them lets users craft requests
that bypass business logic or probe the data model.

### Pydantic at the data boundary

Every write to DynamoDB goes through a Pydantic model:

```python
payment = Payment(
    paymentId=str(uuid.uuid4()),
    landlordId=landlord_id,
    ...
    amount=amount,   # validated as int
)
get_table("payments").put_item(Item=payment.model_dump())
```

Pydantic catches type errors before they hit the database. A string where an int
is expected raises a `ValidationError` at the model layer, not a silent corruption
in DynamoDB.

---

## 13. AWS Credentials — The Right Pattern

This is documented in `CLAUDE.md` and deserves emphasis.

```python
boto3.Session(
    profile_name=os.environ.get("AWS_PROFILE"),   # None in Lambda → IAM role
    region_name=os.environ.get("AWS_REGION_NAME", "us-east-1"),
)
```

| Environment | `AWS_PROFILE` value | Result                              |
|-------------|---------------------|-------------------------------------|
| Local dev   | `default-c1`        | Uses the named profile from `~/.aws/credentials` |
| Lambda      | not set (None)      | boto3 falls back to the execution role via IMDS   |

**Never set `AWS_PROFILE` as a Lambda environment variable.** If you did, boto3 would
look for a profile file that doesn't exist in Lambda's runtime and fail.

**Never hardcode `profile_name="default-c1"`.** That breaks Lambda.

The `os.environ.get("AWS_PROFILE")` pattern is the single line of code that makes the
same boto3 session work in both environments without any `if local else lambda` branching.

---

## 14. Key Engineering Lessons

### On AI Agent design

**The system prompt is your product.**
Write it like it's code — it has logic, edge cases, rules. Bad prompts produce
bad agents. Keep security rules at the top (the model pays more attention to early
content). Use exact tool names so the model knows what to call.

**Inject dynamic state, don't rely on conversation history.**
Claude has context windows and memory limits. Injecting current DB state into the
system prompt per-request (`extra_context`) is more reliable than hoping the model
remembers something from 10 turns ago.

**Return error strings from tools, never raise.**
If a tool raises an exception, Strands returns a hard error to the LLM. If a tool
returns a string like `"No encontré el inquilino 'Juan'."`, Claude handles it
gracefully and tells the user. Design tools to always return a useful string.

**`force=True` is your best friend for testing.**
Any job that gates on a date should have a `force` bypass. You can't wait for
the 1st of the month to test `job_monthly_summary`. Design for testability from day 0.

### On AWS Architecture

**One Lambda per job, not one Lambda + dispatcher.**
A dispatcher Lambda needs read access to everything. Individual Lambdas can have
minimal, specific permissions. You also get independent metrics, alarms, and
the ability to disable one job without touching others.

**DynamoDB TTL is free cleanup.**
For ephemeral data (sessions, conversation history, OTPs, temp tokens), always set
a TTL. DynamoDB deletes items eventually-consistent for free. You pay zero for the
deletion itself. Compare to writing a cron job to clean up old rows.

**One CloudWatch alarm closes the "silent failure" gap that HTTP monitoring misses.**
The webhook Lambda catches all exceptions and returns `200` — Telegram requires this,
otherwise it retries the delivery indefinitely. The side effect: API Gateway always
looks healthy even when the bot is failing every request. Standard uptime checks on
the endpoint are useless here. A single `AWS::CloudWatch::Alarm` on the Lambda
`Errors` metric (threshold: 3 errors in 5 minutes) is the only signal you get if the
bot goes silent at 2am. Without it, you find out from a user complaint, not a page.
Deploy with `--parameter-overrides AlertEmail=you@example.com` to wire in email
notification via SNS.

**Use SAM policy templates.**
`DynamoDBReadPolicy`, `DynamoDBCrudPolicy`, `SESBulkTemplatedCrudPolicy` are all
built-in. They're maintained by AWS and more concise than writing raw IAM JSON.
Use `!Ref` to share a managed policy across multiple functions.

**Secrets Manager dynamic references resolve at deploy time.**
`{{resolve:secretsmanager:...}}` is evaluated during CloudFormation changeset
creation — it's baked into the Lambda environment variable. Updating the secret
alone doesn't update the Lambda. You must redeploy or update the env var directly.

### On Email

**Never use a Gmail/Outlook address as your SES FROM.**
Big email providers publish strict DMARC policies. SES can't pass DMARC alignment
for a domain it doesn't control. Always use a domain you own.

**DKIM CNAMEs are better than TXT records for key rotation.**
SES uses CNAME-based DKIM so they can rotate signing keys on their side without
you touching DNS. If they used TXT, you'd have to update Route 53 every rotation.

**SES sandbox ≠ spam folder.**
Sandbox mode restricts *who you can send to* (only verified addresses).
Landing in spam is a separate deliverability issue caused by poor authentication
(SPF/DKIM/DMARC). Fix deliverability first, then request production access.

### On Python

**Pydantic models as the DynamoDB write gate.**
Never write a raw dict to DynamoDB. Always go through a model. Type errors surface
immediately as `ValidationError`, not as silent bad data in production.

**Module-level globals as request context in Lambda.**
Lambda processes one request at a time per execution environment. A module-level
dict (`CURRENT_CONTEXT`) is a clean way to pass request-scoped data to tools
without threading it through every function signature. Just remember to
`clear()` and `update()` at the start of each request.

**`os.environ.get("X")` returns `None`, not `""`.**
`boto3.Session(profile_name=None)` correctly falls back to default credential
resolution. `boto3.Session(profile_name="")` tries to find a profile named `""`
and may behave unexpectedly. Use `.get()` not `.get("X", "")` for AWS_PROFILE.

**`asyncio.get_event_loop()` is deprecated in Python 3.10+ and breaks in 3.12.**
We shipped `asyncio.get_event_loop().run_until_complete(bot.send_message(...))` in the
webhook handler. Lambda runs Python 3.12. In some 3.12 thread contexts there is no
running event loop set, so `get_event_loop()` raises `DeprecationWarning` or
`RuntimeError` depending on the minor version and execution environment. The fix is
`asyncio.run(...)` — creates a fresh event loop, runs the coroutine, tears it down.
One line, eliminates version-dependent behavior, works identically in local dev and
Lambda. Caught this while reviewing the handler after writing the tests.

**Tests catch bugs that code review misses.**
Writing the first unit test for `parse_money` surfaced a real correctness bug:
`parse_money("1.5M")` was returning `15_000_000` instead of `1_500_000`. The
dot-strip (`text.replace(".", "")`) ran *after* the `m` suffix was removed — so the
decimal point in `"1.5"` was treated as a Colombian thousands separator and stripped,
turning `1.5` into `15`. The fix is one conditional: only strip dots when no multiplier
suffix was present. This bug had shipped; a test would have caught it on day one.

---

*Built with: Python 3.12, Strands Agents SDK, AWS SAM, Amazon Bedrock (Claude Sonnet 4.6),
DynamoDB, SES, EventBridge, API Gateway, Secrets Manager, Route 53.*

*Deployed to: AWS us-east-1 | Stack: miarriendobot | Domain: bacatacloud.com*
