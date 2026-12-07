# Records schema

```mermaid
erDiagram
    COUNTRY ||--o| COUNTRY_CONFIG : configures
    COUNTRY ||--o{ COUNTRY_MEMBERSHIP : scopes
    USER ||--o{ COUNTRY_MEMBERSHIP : holds
    COUNTRY ||--o{ DISTRICT : owns
    COUNTRY ||--o{ PROGRAM : owns
    COUNTRY ||--o{ BENEFICIARY_RECORD : owns
    DISTRICT ||--o{ BENEFICIARY_RECORD : locates
    PROGRAM ||--o{ BENEFICIARY_RECORD : serves
    USER ||--o{ BENEFICIARY_RECORD : registers
    USER |o--o{ BENEFICIARY_RECORD : reviews
    COUNTRY ||--o{ AUDIT_EVENT : scopes
    USER ||--o{ AUDIT_EVENT : performs
    BENEFICIARY_RECORD ||..o{ AUDIT_EVENT : "identified by type and ID"
```

## Integrity decisions

- Each user can hold one membership per country. District names, program names, and beneficiary references are unique within a country. The record status is checked in the database, and the reviewer and review time are set together.
- Registration validates the selected district and active program against the country on both backends. PostgreSQL also checks the district and program relationships using composite foreign keys and makes the country of a record, district, or program immutable with update triggers. Country reassignment would change who can see the record and separate it from its original audit events.
- Live registration inserts the record and its audit event in one transaction. The audit target is recorded by object type and ID. Synthetic historical records are flagged as imported. Verification references can repeat because the brief defines no person-level uniqueness rule. The admin detail shows only whether verification was provided.
- Indexes begin with country for status, registration date, program, and audit time. Memberships are indexed by country and role for the user directory. Apply the migrations with `python manage.py migrate`. The SQLite fallback uses application-level relationship validation, and PostgreSQL supplies the additional storage guarantees.

## AI assistance

Codex assisted with significant portions of the records implementation and hardening, including the records schema and migrations, registration service, admin forms and filters, demo commands, provenance checks, and regression tests. Codex also drafted the records setup instructions and this schema summary.
