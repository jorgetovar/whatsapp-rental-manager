# Phase 4 — WhatsApp + AgentCore Production (📋 Planned)

Move from Telegram dogfooding to WhatsApp production, and deploy the agent to Amazon Bedrock AgentCore Runtime for proper isolation and managed memory.

---

## M1 — WhatsApp channel (AWS End User Messaging)

### Why WhatsApp over Telegram
- ~92% reach among Colombian internet users
- Carrier-verified phone number — enables auto-grant trust (Telegram cannot do this)
- Business-initiated utility templates cost ~$0.0008 in Colombia (nearly free)
- User-initiated conversations are free within the 24-hour service window

### Architecture

```
WhatsApp → AWS End User Messaging (Social) → SNS → SQS (+DLQ)
    → Bridge Lambda
        ├── verify Meta webhook signature
        ├── extract carrier-verified sender phone
        ├── resolve role (DynamoDB)
        └── invoke AgentCore Runtime (IAM SigV4)
```

### Key differences from Telegram adapter

| | Telegram (dev) | WhatsApp (prod) |
|--|----------------|-----------------|
| Phone identity | `dev_phone_map.json` lookup | Carrier-verified by Meta |
| Business-initiated | Free (no approval) | Requires approved utility template |
| Tenant opt-in | Not required | Required before first outbound message |
| Per-message cost | Free | ~$0.0008 utility (Colombia) |

### Steps
1. Complete Meta business verification (allow multi-day)
2. Submit utility templates for: rent-due reminder, late-payment alert, monthly summary, tenant opt-in
3. Replace `bridge/telegram_adapter.py` with EUM Lambda handler
4. All agent tools and role resolver are unchanged

### Tenant opt-in flow
The tenant hasn't messaged first → business-initiated requires approved template:
> "Soy el asistente de arriendos de [landlord]. ¿Autorizas recibir recordatorios de pago por aquí?"
Tenant replies → 24h free window opens → store `ConsentRecord`.

---

## M2 — AgentCore Runtime deployment

Replace the in-process Strands agent with Amazon Bedrock AgentCore Runtime.

### Benefits
- **microVM isolation per session** — sessions can't read each other's memory or filesystem
- **Managed memory** — namespaced by `landlord:{phone}`, survives bot restarts
- **Identity** — Runtime validates IAM/JWT token, injects `role + landlordId` as trusted context
- **Observability** — built-in traces to CloudTrail + CloudWatch

### Migration

```python
# Before: direct agent call in bridge
rental_agent = create_agent()
response = rental_agent(text)

# After: invoke AgentCore Runtime endpoint
agentcore_client.invoke_runtime(
    agentRuntimeId=RUNTIME_ID,
    sessionId=session_id,
    payload={"message": text, "callerContext": caller.model_dump()},
)
```

`agent/agent.py` is wrapped in an AgentCore Runtime handler — the tools, system prompt, and DynamoDB calls are unchanged.

### Memory namespacing
Long-term memory key pattern: `landlord-{landlordId}:tenant-{tenantPhone}`
Prevents cross-tenant memory leaks (equivalent to the Asana MCP incident vector).

---

## Security release gate

Before shipping multi-tenant production:
- [ ] Automated cross-tenant tests: attempt to read another landlord's data → assert failure
- [ ] Prompt injection red-team: craft tenant message attempting to access other lease data
- [ ] DynamoDB fine-grained access: `dynamodb:LeadingKeys` condition tied to `landlordId`
- [ ] Verify webhook authenticity: Meta signature validation on every EUM event
