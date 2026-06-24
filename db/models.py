from pydantic import BaseModel


class Landlord(BaseModel):
    landlordId: str
    name: str
    phone: str
    email: str = ""
    taxId: str = ""
    tier: str = "pooled"
    createdAt: str
    telegramChatId: str = ""


class Property(BaseModel):
    propertyId: str
    landlordId: str
    alias: str
    address: str = ""
    city: str = ""
    canon: int
    adminFee: int = 0
    adminPaymentUrl: str = ""
    adminPaidThrough: str = ""
    adminDueDay: int = 0
    adminReminder: bool = False
    status: str = "vacant"


class Tenant(BaseModel):
    landlordId: str
    tenantPhone: str
    name: str
    docId: str = ""
    email: str = ""
    telegramChatId: str = ""


class Lease(BaseModel):
    leaseId: str
    landlordId: str
    propertyId: str
    tenantPhone: str
    canon: int
    dueDay: int
    startDate: str
    endDate: str = ""
    status: str = "active"
    consentId: str = ""
    contractId: str = ""
    incrementBasis: str = "IPC"


class Payment(BaseModel):
    paymentId: str
    landlordId: str
    leaseId: str
    tenantPhone: str
    period: str  # YYYY-MM
    amount: int
    method: str = "other"  # nequi/daviplata/transfer/cash/other
    status: str = "paid"   # paid/late/pending
    dueDate: str
    paidDate: str = ""
    sourceMessageId: str = ""
    receiptKey: str = ""


class Issue(BaseModel):
    issueId: str
    landlordId: str
    propertyId: str
    reportedByPhone: str
    description: str
    status: str = "open"
    cost: int = 0
    date: str


class ConsentRecord(BaseModel):
    consentId: str
    subjectPhone: str
    scope: str  # data_treatment / bureau_check / share_signal
    policyVersion: str = "1.0"
    timestamp: str
    channel: str = "telegram"
    evidenceMessageId: str = ""


class CallerContext(BaseModel):
    role: str           # landlord / renter
    landlordId: str
    leaseId: str = ""
    tenantPhone: str = ""
    sessionId: str = ""
