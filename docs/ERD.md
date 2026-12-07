# Database design

The platform stores every country in one PostgreSQL 16 schema. Each operational row belongs to exactly one country, and PostgreSQL enforces that ownership as well as the application. This document covers the entity relationships, each table, the integrity rules, the indexes and how migrations are managed.

Related documents: [ARCHITECTURE.md](ARCHITECTURE.md) for how the schema is used, [records.md](records.md) for the records summary, and [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md#record-integrity) for the reasoning.

## 1. Entity relationship diagram

```mermaid
erDiagram
    COUNTRY ||--o| COUNTRY_CONFIG : "is configured by"
    COUNTRY ||--o{ COUNTRY_MEMBERSHIP : "has"
    USER ||--o{ COUNTRY_MEMBERSHIP : "holds"
    COUNTRY_MEMBERSHIP ||--o{ MEMBERSHIP_CHANGE : "history"
    USER ||--o{ MEMBERSHIP_CHANGE : "made"
    COUNTRY ||--o{ DISTRICT : "contains"
    COUNTRY ||--o{ PROGRAM : "runs"
    COUNTRY ||--o{ BENEFICIARY_RECORD : "owns"
    DISTRICT ||--o{ BENEFICIARY_RECORD : "locates"
    PROGRAM ||--o{ BENEFICIARY_RECORD : "enrols"
    USER ||--o{ BENEFICIARY_RECORD : "registered"
    USER |o--o{ BENEFICIARY_RECORD : "reviewed"
    COUNTRY ||--o{ AUDIT_EVENT : "scopes"
    USER ||--o{ AUDIT_EVENT : "performed"
    BENEFICIARY_RECORD |o..o{ AUDIT_EVENT : "identified by type and ID"
    COUNTRY_MEMBERSHIP |o..o{ AUDIT_EVENT : "identified by type and ID"

    COUNTRY {
        bigint id PK
        varchar name UK "max 100"
        varchar code UK "three uppercase letters"
        varchar timezone "IANA name"
        varchar currency "three uppercase letters"
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    COUNTRY_CONFIG {
        bigint id PK
        bigint country_id FK,UK
        varchar workflow "registry key"
        boolean requires_approval
        boolean requires_verification_reference
        timestamptz updated_at
    }

    USER {
        bigint id PK
        varchar username UK
        varchar password "salted hash"
        boolean is_active
        boolean is_staff
        boolean is_superuser
        boolean is_demo_account
    }

    COUNTRY_MEMBERSHIP {
        bigint id PK
        bigint user_id FK
        bigint country_id FK
        varchar role "country_admin or country_officer"
        boolean is_active
        timestamptz created_at
    }

    MEMBERSHIP_CHANGE {
        bigint id PK
        bigint actor_id FK
        bigint membership_id FK
        varchar previous_role "blank when created"
        boolean previous_active "null when created"
        varchar role
        boolean is_active
        timestamptz created_at
    }

    DISTRICT {
        bigint id PK
        bigint country_id FK
        varchar name
    }

    PROGRAM {
        bigint id PK
        bigint country_id FK
        varchar name
        boolean is_active
    }

    BENEFICIARY_RECORD {
        bigint id PK
        bigint country_id FK
        varchar beneficiary_reference
        bigint district_id FK "with country_id"
        bigint program_id FK "with country_id"
        varchar status "pending, active or rejected"
        date registration_date
        varchar verification_reference "nullable, write-only"
        bigint created_by_id FK
        bigint reviewed_by_id FK "nullable"
        timestamptz reviewed_at "nullable"
        boolean is_imported
        timestamptz created_at
        timestamptz updated_at
    }

    AUDIT_EVENT {
        bigint id PK
        bigint actor_id FK
        bigint country_id FK
        varchar action
        varchar object_type
        bigint object_id
        jsonb metadata
        timestamptz created_at
    }
```

A country needs its configuration before it can grant access, so `||--o|` describes the schema during provisioning. The admin creates both in one transaction (see [section 3](#3-integrity-rules)).

The HQ role is not a table of its own. It is the permission `countries.view_all_countries`, granted through Django's `auth_group` ("LEP Administrators") and `auth_permission` tables. The token blacklist uses Simple JWT's `token_blacklist_outstandingtoken` and `token_blacklist_blacklistedtoken` tables. Django's session, content type, permission and admin log tables are omitted from the diagram.

## 2. Tables

### 2.1 `countries_country`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | bigint | no | Primary key. |
| `name` | varchar(100) | no | Unique. |
| `code` | varchar(3) | no | Unique. Three uppercase letters, such as `WES`. |
| `timezone` | varchar(64) | no | A valid IANA time zone. Defaults to `UTC`. It sets the country's "today" for registration dates and the 30-day dashboard window. |
| `currency` | varchar(3) | no | Three uppercase letters. Defaults to `USD`. |
| `is_active` | boolean | no | Defaults to `false`. An inactive country grants no access. |
| `created_at`, `updated_at` | timestamptz | no | |

Declares the permission `view_all_countries`. `AssignedCountry` is a proxy model on this table that gives business users a read-only admin page, separate from the operator's editor.

### 2.2 `countries_countryconfig`

| Column | Type | Null | Notes |
|---|---|---|---|
| `country_id` | bigint | no | Unique one-to-one link to the country. Deleting the country deletes its configuration. |
| `workflow` | varchar(32) | no | A key from `countries/workflows.py`. Defaults to `standard`. |
| `requires_approval` | boolean | no | New records start `pending` when true. |
| `requires_verification_reference` | boolean | no | Registration requires a verification reference when true. |
| `updated_at` | timestamptz | no | |

### 2.3 `accounts_user`

Django's `AbstractUser` columns (username, password hash, names, email, `is_active`, `is_staff`, `is_superuser`, dates), plus:

| Column | Type | Null | Notes |
|---|---|---|---|
| `is_demo_account` | boolean | no | Marks accounts the demo commands created or adopted, so reruns never take over another account. Not editable in forms. |

Declares the permission `provision_platform` for delegated platform operators.

### 2.4 `accounts_countrymembership`

| Column | Type | Null | Notes |
|---|---|---|---|
| `user_id` | bigint | no | Deleting a user deletes their memberships, unless a membership change protects them (2.5). |
| `country_id` | bigint | no | Protected: a country with memberships cannot be deleted. |
| `role` | varchar(20) | no | `country_admin` or `country_officer`. |
| `is_active` | boolean | no | Suspension sets this to false without losing history. |
| `created_at` | timestamptz | no | |

### 2.5 `accounts_membershipchange`

One row for every successful change to a membership, made either by an operator or by a country administrator's suspension or reactivation.

| Column | Type | Null | Notes |
|---|---|---|---|
| `actor_id` | bigint | no | Who made the change. Protected. |
| `membership_id` | bigint | no | The membership changed. Protected, so history keeps its membership. |
| `previous_role`, `previous_active` | varchar(20), boolean | blank / yes | Empty when the membership was created. |
| `role`, `is_active` | varchar(20), boolean | no | The resulting values. |
| `created_at` | timestamptz | no | |

### 2.6 `records_district` and `records_program`

| Column | Type | Null | Notes |
|---|---|---|---|
| `country_id` | bigint | no | Protected. Cannot change after creation (PostgreSQL trigger). |
| `name` | varchar(100) | no | Unique within the country. |
| `is_active` | boolean | no | Program only. Inactive programs accept no new registrations. |

Each table also has a unique `(id, country_id)` pair. It adds nothing new for a single row, but the composite foreign keys from records need it as their target.

### 2.7 `records_beneficiaryrecord`

| Column | Type | Null | Notes |
|---|---|---|---|
| `country_id` | bigint | no | Owning country. Protected. Cannot change after creation (PostgreSQL trigger). |
| `beneficiary_reference` | varchar(40) | no | 3–40 letters, digits or hyphens. Unique within the country. |
| `district_id` | bigint | no | Protected. Must belong to the record's country. |
| `program_id` | bigint | no | Protected. Must belong to the record's country, and be active at registration. |
| `status` | varchar(16) | no | `pending`, `active` or `rejected`. |
| `registration_date` | date | no | Not after today in the country's time zone. The service checks the country's local calendar at registration time. |
| `verification_reference` | varchar(64) | yes | Blank or whitespace-only input is stored as `NULL`. Never returned by the API. Not unique (see [decision](TECHNICAL_DECISIONS.md#record-integrity)). |
| `created_by_id` | bigint | no | The registering user. Protected. Ownership is never inferred from it. |
| `reviewed_by_id`, `reviewed_at` | bigint, timestamptz | yes | Set together when a pending record is approved or rejected. |
| `is_imported` | boolean | no | True for seeded historical rows, which have no audit event. |
| `created_at`, `updated_at` | timestamptz | no | |

### 2.8 `records_auditevent`

| Column | Type | Null | Notes |
|---|---|---|---|
| `actor_id` | bigint | no | Who acted. Protected. |
| `country_id` | bigint | no | The country the change belongs to. Protected. |
| `action` | varchar(40) | no | `record.created`, `record.approved`, `record.rejected`, `membership.suspended` or `membership.reactivated`. |
| `object_type`, `object_id` | varchar(40), bigint | no | The target, such as `beneficiary_record` 301. |
| `metadata` | jsonb | no | Details such as the initial status, the review note and the approval rule at review time, or the officer's user ID. Never a verification reference. |
| `created_at` | timestamptz | no | |

Every audit event is written in the same transaction as its change. If the audit write fails, the change rolls back.

## 3. Integrity rules

| Rule | Enforced by |
|---|---|
| Country name and code are unique | `UNIQUE` on each column. |
| One membership per user and country | `one_membership_per_user_country` on `(user_id, country_id)`. |
| Membership role is valid | `valid_country_membership_role` check constraint. |
| District and program names are unique within a country | `district_country_name_uniq` and `program_country_name_uniq` on `(country_id, name)`. |
| Beneficiary reference is unique within a country | `rec_country_ref_uniq` on `(country_id, beneficiary_reference)`. A duplicate, even from a race, becomes a field error. |
| Record status is valid | `rec_valid_status` check constraint. |
| Reviewer and review time are set together | `rec_review_fields_paired` check constraint. |
| A record's district and program belong to its country | Composite foreign keys `rec_district_country_fk` `(district_id, country_id)` and `rec_program_country_fk` `(program_id, country_id)` on PostgreSQL, referencing the unique `(id, country_id)` pairs. The registration service checks the same rule on every backend. |
| A country never changes for a record, district or program | `BEFORE UPDATE OF country_id` triggers on the three tables raise a check violation on PostgreSQL. |
| Referenced rows are not deleted | `PROTECT` on every foreign key to countries, districts, programs, memberships and acting users. Only a country's configuration and a user's unprotected memberships cascade. |
| Configuration exists before access | `save_country` saves a new country inactive, then its configuration, then the requested activity, all in one transaction. `available_countries()` ignores a country without a recognised workflow. |
| Registration date is not in the future | Checked by the registration service in the country's time zone. |

Django applies the documented `PROTECT` and `CASCADE` policies through its deletion collector. The dotted audit links are alternatives. Each event identifies one record or membership by its type and numeric ID, without a database foreign key.

A test bypasses the registration service and writes a record with another country's program directly through the ORM. PostgreSQL rejects it with `IntegrityError`. Another test shows the trigger refusing a country change.

## 4. Indexes

| Index | Columns | Serves |
|---|---|---|
| `rec_country_status_idx` | `(country_id, status)` | Status counts on the dashboards and the status filter. |
| `rec_country_regdate_idx` | `(country_id, registration_date DESC)` | Default ordering, date-range filters and the 30-day window. |
| `rec_country_program_idx` | `(country_id, program_id)` | Program breakdowns and the program filter. |
| `rec_country_ref_uniq` | `(country_id, beneficiary_reference)` | Uniqueness and the reference prefix search within a country. |
| `mem_country_role_idx` | `(country_id, role)` | Directory filters by country and role. Kept after measurement (below). |
| `one_membership_per_user_country` | `(user_id, country_id)` | Uniqueness, and the per-request lookup of a user's memberships. |
| `audit_country_created_idx` | `(country_id, created_at DESC)` | A country's audit trail in time order. |
| `district_id_country_uniq`, `program_id_country_uniq` | `(id, country_id)` | Targets of the composite foreign keys. |

Django creates indexes for foreign-key lookups. Unique constraints also provide indexes, including the one-to-one country configuration key. The migrations version the explicit indexes and constraints.

The membership index was tested with `EXPLAIN (ANALYZE, BUFFERS)` on 45,000 synthetic memberships. It reduced shared buffer reads for selective role filters, and PostgreSQL ignored it for unselective ones. A proposed `(user_id, is_active)` index changed nothing, because the unique `(user_id, country_id)` index already serves that lookup, so it was not added. The figures are in [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md#directory-index-measurement).

At much larger volumes, `records_beneficiaryrecord` could be list-partitioned by `country_id`. This would require revisiting primary keys, foreign keys and the plans for both scoped reads and HQ aggregates.

## 5. Migrations

| Migration | Change |
|---|---|
| `accounts.0001_initial` | The custom user model, created before any other table refers to users. |
| `countries.0001_initial` | Countries, their configuration and the read-only proxy model. |
| `accounts.0002_country_memberships` | Memberships with their uniqueness and role constraints, membership history, and the operator permission. |
| `accounts.0003_demo_account_provenance` | `is_demo_account` on users. |
| `accounts.0004_membership_country_role_index` | The `(country_id, role)` membership index. |
| `records.0001_initial` | Districts, programs, beneficiary records and audit events, with their constraints and indexes. |
| `records.0002_country_ownership` | The composite foreign keys, as raw SQL on PostgreSQL with reverse SQL. The unique `(id, country_id)` pairs remain in model state, so `makemigrations --check` stays clean. |
| `records.0003_immutable_country` | The country immutability triggers on PostgreSQL, with a reverse function, and a validator on verification references. |

The LEP Administrators group and its permission are not created by a migration. Django creates model permissions only after all migrations have run, so an idempotent `post_migrate` handler in the `countries` app grants the group its permission. Demo data comes from the `seed_demo` command, which refuses to run unless debug is on.

**Across environments.**

- Migrations are generated, reviewed with the code that needs them, and committed in the same pull request. Each one has a single purpose.
- CI applies every migration to an empty PostgreSQL 16 database twice, to show a rerun is harmless. It also runs `makemigrations --check` to catch missing migrations, and the setup rehearsal migrates a second empty database.
- A release runs `migrate` once before new processes take traffic. Production changes follow expand, backfill, contract. First add nullable columns or new tables, and deploy code that handles both shapes. Then backfill in batches. Remove the old shape only in a later release. Large indexes would be created with `AddIndexConcurrently`.
- PostgreSQL-only operations (the composite keys and triggers) run only on PostgreSQL. A SQLite quick-look database still migrates, without those guarantees.

## 6. Future schema work

- **Row-level security** on country-owned tables, keyed on the request's visible countries, as a backstop beneath application scoping.
- **Audit immutability.** A trigger rejecting `UPDATE` and `DELETE` on `records_auditevent`.
- **Separate beneficiaries from enrolments** if one person can join several programs: a `Beneficiary` with `ProgramEnrolment` rows, and a person-level identity rule if the business defines one.
- **Country-owned detail tables** for workflows that need data of their own, each keyed to the record and its country.
- **Column-level encryption** for personal identifiers if real names or national identifiers are stored.
