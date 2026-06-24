# Phase 3 — Contract RAG (📋 Planned)

Landlords upload lease PDFs. Renters ask natural language questions about their own contract. Answers come from the actual document, not from structured fields.

---

## Problem

Renters frequently ask contract-specific questions:
- "¿Cuál es el preaviso para terminar?"
- "¿Se permiten mascotas?"
- "¿Quién paga la administración?"

These answers live in the PDF, not in the structured Lease record.

---

## Flow

```
Landlord sends PDF → S3 (KMS encrypted)
    │
    ▼
Parse Lambda
    ├── extract structured fields (canon, dueDay, endDate, incrementBasis)
    │       → pre-fill / update Lease record in DynamoDB
    └── ingest into Bedrock Knowledge Base
            → chunk + embed + store in vector store
            → tag with metadata: {landlordId, leaseId}

Renter: "¿cuál es el preaviso?"
    → retrieve tool queries KB with metadata filter leaseId=<caller's leaseId>
    → answer from their contract only — never another lease's document
```

---

## Components

### S3 storage
- Bucket: `rentaclara-contracts-{accountId}`
- Key pattern: `{landlordId}/{leaseId}/{filename}.pdf`
- KMS encrypted, S3 block-public, short-TTL presigned URLs for access

### Parse Lambda
- Triggered on S3 `ObjectCreated` event
- Extracts: canon, dueDay, startDate, endDate, incrementBasis, preaviso
- Updates Lease record in DynamoDB (pre-fills missing fields)
- Triggers Bedrock KB ingestion job

### Bedrock Knowledge Base
- One shared KB (pooled) with `leaseId` + `landlordId` as metadata fields
- Vector store: **Aurora Serverless v2 pgvector** (cheaper at low scale) or OpenSearch Serverless
- Chunking: 1000 tokens, 200 overlap

### New Strands tool: `query_contract`

```python
query_contract(question: str) -> str
```

- Available to renters only (`role == renter`)
- Calls Bedrock KB retrieve with mandatory metadata filter: `leaseId == caller's leaseId`
- A renter can never retrieve chunks from another lease — enforced at the retrieval layer, not just the prompt

### Security
- Metadata filter on `leaseId` is non-negotiable — applied server-side, not model-side
- Treat all PDF text as untrusted input (a contract could carry injected prompts)
- Agent never echoes another party's PII from retrieved chunks

---

## Contract record (new DynamoDB table or field)

```
contractId    PK
landlordId    scope key
leaseId       scope key
s3Key         path to PDF
kbStatus      pending / indexed / failed
uploadedAt    ISO datetime
```

---

## Out of scope for this phase

- Landlord querying across all contracts
- Contract comparison or templates
- E-signature integration
