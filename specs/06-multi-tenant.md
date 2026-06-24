# Phase 5 — Multi-Landlord & Tenant Profiles (📋 Planned)

Open the platform to many landlords, each fully isolated. Build per-landlord payment history profiles per tenant.

---

## Goals

- Any landlord can self-onboard via WhatsApp — no manual setup
- Each landlord's data is fully isolated from others
- Landlords see a payment behavior profile for each of their tenants (private to them)
- Optional companion web app for landlords who want a dashboard

---

## Multi-tenancy model

**Start pooled-with-namespaces** — shared infrastructure, tenant context from token:
- All data partitioned by `landlordId` in DynamoDB (already done)
- AgentCore Memory namespaced per landlord
- IAM scoped per operation to `landlordId`

**Promote heavy landlords to silo** — dedicated Runtime + separate IAM per tenant for max isolation (>50 properties or enterprise tier).

---

## Tenant payment profile (per landlord, private)

Accumulated automatically from payment history. Never shared across landlords.

```
TenantProfile
    landlordId + tenantPhone    composite key
    paymentsOnTime              int
    paymentsLate                int
    avgDaysLate                 float
    score                       float  (0–1, derived)
    lastUpdated                 ISO datetime
```

Updated by a Lambda each time a payment is logged.

Landlord can query: "¿cómo ha pagado Juan históricamente?" →
> "Juan lleva 18 meses contigo: 16 pagos a tiempo, 2 tardíos (promedio 4 días de retraso). Score: 0.89 ✅"

---

## Consent requirements

- At onboarding: *aviso de privacidad* + *tratamiento de datos* (Ley 1581) — already implemented
- Profile building is implicit from logged payments — covered by the existing consent scope
- No cross-landlord sharing in this phase

---

## Companion web app (optional)

For landlords who prefer a dashboard over chat.

- Auth: Cognito → JWT → AgentCore Identity
- Read-only views: properties, tenants, payments, expenses, tenant profiles
- Mobile-first (landlords are on phones)
- Built separately — chat remains the primary interface

---

## Data model additions

```
TenantProfile table (new)
    PK: landlordId + tenantPhone
    paymentsOnTime, paymentsLate, avgDaysLate, score, lastUpdated

Landlord.tier field (already exists)
    pooled  → shared infra with namespace isolation
    siloed  → dedicated Runtime + IAM (future)
```

---

## Out of scope for this phase

- Cross-landlord tenant data sharing (Phase 6)
- Bureau / credit checks
- SIC registration (required before Phase 6)
