# Architecture

This document explains how the LEP Multi-Country Platform is structured and why. It covers how country data is isolated, how countries vary without duplicated code, how headquarters sees consolidated figures, how clients communicate securely with the platform, and how the platform would be deployed across Westeros, Essos and Ulthos.

Related documents: [ERD.md](ERD.md) for the schema, [API.md](API.md) for the endpoints, and [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md) for alternatives, trade-offs and the reflection answers.

## 1. Goals and how they are met

| Goal from the brief | How the prototype meets it |
|---|---|
| A central dashboard across all countries | The HQ overview counts live records in every active, configured country in one grouped query, in the browser and at `GET /api/v1/dashboard/`. |
| Independent country operations | Every operational row belongs to one country. Country staff see, register and review records only in their assigned countries. |
| Country-specific configuration and workflows | Each country has a typed configuration that the shared registration and review code reads. No code branches on a country's name or code. |
| Secure communication through APIs | A versioned REST API requires authentication, applies the same country policy as the browser, enforces rate limits and never returns another country's data. |
| Room for more countries | A fourth country is a data change: a country, its configuration, its districts and programs, and its memberships. A test provisions one this way. |

The design principle is the simplest architecture that meets these goals and leaves a clear path for later needs: a modular monolith on one database.

## 2. System context

```mermaid
flowchart LR
    subgraph People["People and clients"]
        HQ["LEP administrator<br/>(headquarters, read-only)"]
        CA["Country administrator"]
        CO["Country officer"]
        OP["Platform operator"]
        CLIENT["API clients<br/>(scripts, country systems)"]
    end

    PROXY["TLS proxy (production)<br/>static files, body-size and<br/>coarse per-IP limits"]

    subgraph App["Django application (Gunicorn in production)"]
        WEB["Browser dashboards<br/>session login"]
        ADMIN["Django admin<br/>role-aware, country-scoped"]
        API["REST API /api/v1/<br/>JWT or session + CSRF"]
        DOMAIN["Domain apps<br/>accounts · countries · records · reporting"]
    end

    PG[("PostgreSQL 16<br/>one shared schema,<br/>country-keyed rows")]
    REDIS[("Redis 7<br/>shared rate-limit counters")]

    HQ --> PROXY
    CA --> PROXY
    CO --> PROXY
    OP --> PROXY
    CLIENT --> PROXY
    PROXY --> WEB
    PROXY --> ADMIN
    PROXY --> API
    WEB --> DOMAIN
    ADMIN --> DOMAIN
    API --> DOMAIN
    DOMAIN --> PG
    API --> REDIS
```

The browser dashboards, the Django admin and the REST API are three entry points into the same domain code. They share one access policy, the same scoped querysets, the same domain operations for writes and the same reporting functions. The HTML views never call the API over HTTP.

In local development `runserver` replaces Gunicorn and the proxy, and Docker Compose provides PostgreSQL and Redis.

## 3. Application structure

```mermaid
flowchart TB
    subgraph ve_platform["ve_platform (project)"]
        SETTINGS["settings.py<br/>values from env.py"]
        URLS["urls.py: pages, admin, health"]
        APIURLS["api_urls.py: every /api/v1/ route"]
    end

    subgraph core["core"]
        VIEWS["views.py: dashboards, health"]
        COREAPI["api.py: error envelope, throttles,<br/>pagination, query validation"]
        AUTH["authentication.py: session with CSRF"]
    end

    subgraph countries["countries"]
        POLICY["policy.py: who sees and writes which country"]
        SCOPEADMIN["admin_access.py: CountryScopedAdmin"]
        CMODELS["Country, CountryConfig, workflows.py"]
    end

    subgraph accounts["accounts"]
        AMODELS["User, CountryMembership, MembershipChange"]
        ASERV["services.py: memberships, officer suspension"]
        AAPI["api.py: tokens, user directory, memberships"]
    end

    subgraph records["records"]
        RMODELS["District, Program, BeneficiaryRecord, AuditEvent"]
        RSERV["services.py: register, review_record"]
        RAPI["api.py: records, approve, reject"]
    end

    subgraph reporting["reporting"]
        REP["services.py: metric definitions,<br/>lep_overview, country_report"]
        REPAPI["api.py: dashboards"]
    end

    APIURLS --> AAPI & RAPI & REPAPI
    VIEWS --> REP
    AAPI & RAPI & REPAPI --> COREAPI
    RAPI --> RSERV
    AAPI --> ASERV
    RSERV & ASERV & REP --> POLICY
    SCOPEADMIN --> POLICY
    POLICY --> CMODELS & AMODELS
    RMODELS --> CMODELS
```

Each domain app follows one layout, so code is where a Django developer expects it:

| Module | Responsibility |
|---|---|
| `models.py` | Tables, constraints and indexes. |
| `services.py` | Named domain operations for every business write: `register` and `review_record` in `records`, `set_membership` and `set_officer_membership_active` in `accounts`, and `save_country` in `countries`. Record writes and officer status changes include an audit event in their transaction. Operator membership edits create membership history. Country configuration changes use a separate transactional service. |
| `serializers.py` | API input validation and explicit output fields. A serializer passes validated input to a domain operation and never writes on its own. |
| `api.py` | DRF views: authentication, route permission, throttles, scoped querysets, then a domain operation or a reporting function. |
| `admin.py` | Django admin pages. Business pages use the scoped admin mixin, and admin actions call the same domain operations as the API. |
| `tests/` | The app's tests. Cross-cutting tests live in `ve_platform/tests/`. |

Cross-cutting behaviour is written once. Country scoping lives in `countries/policy.py`. The error envelope, throttles, pagination and query-parameter validation live in `core/api.py`. The scoped admin behaviour lives in `countries/admin_access.py`.

## 4. Multi-tenancy

### 4.1 Tenant model

A **country is the tenant**. Westeros, Essos and Ulthos are rows in `countries_country`. Districts, programs, beneficiary records, audit events and memberships each carry a required country foreign key. All countries share one PostgreSQL schema. The alternatives, a schema or a database per country, are compared in [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md#application-structure-and-tenancy).

```mermaid
flowchart LR
    subgraph Shared["Shared by all countries"]
        U["Users"]
        G["LEP Administrators group<br/>countries.view_all_countries"]
    end
    subgraph WES["Westeros rows"]
        WC["Country + configuration"]
        WM["Memberships"]
        WR["Districts, programs,<br/>records, audit events"]
    end
    subgraph ESS["Essos rows"]
        EC["Country + configuration"]
        EM["Memberships"]
        ER["Districts, programs,<br/>records, audit events"]
    end
    U --> WM
    U --> EM
    U --> G
    WM --> WC
    EM --> EC
    WR --> WC
    ER --> EC
```

### 4.2 Who can do what

| Identity | How it is granted | Authority |
|---|---|---|
| LEP administrator | The **LEP Administrators** group, which grants `countries.view_all_countries` | Reads every active, configured country, its records, its dashboards and its directory. Read-only, even when the account also holds a local membership. |
| Country administrator | An active `country_admin` membership | Reads its countries. Registers, approves and rejects records there, and suspends or reactivates officer memberships there. |
| Country officer | An active `country_officer` membership | Reads its countries and registers records there. |
| Platform operator | Superuser, or staff with `accounts.provision_platform` | Provisions accounts, countries, configurations, reference data and memberships in the admin. Not a business role. |

One person can hold different roles in different countries. The seeded `mixed_role` administers Essos and is an officer in Westeros. `is_staff` only admits a user to the admin site and grants no business authority.

### 4.3 Isolation in layers

| Layer | Mechanism | What a caller sees on failure |
|---|---|---|
| Authentication | Session login for the browser and admin. JWT bearer or session with CSRF for the API. Business routes require authentication. The token endpoints accept credentials or tokens. Schema and Swagger are available in enabled debug environments. | `401` with `WWW-Authenticate`, or the sign-in page |
| Effective access | `countries/policy.py` reads the database on every request. A membership counts only while the user, membership and country are active and the country has a recognised workflow. HQ is resolved from the permission. | Nothing is cached, so revocations apply on the next request |
| Query scoping | Lists, details, dashboards, the directory and admin pages start from scoped querysets (`visible_countries`, `scope_country_rows`, `directory_memberships`), then filter, order and paginate. | Out-of-scope objects return `404`, and lists are empty |
| Write authority | Registration and review lock the actor and country. Officer status changes lock the actor and membership. These operations recheck authority (`writable_countries`, administrator checks). | `403` for a visible target the caller may not change |
| Input discipline | Unknown or repeated query parameters are refused. Status, creator and reviewer fields in a request are ignored. District and program are resolved inside the chosen country. | `400` with field details |
| Database integrity | Composite foreign keys keep a record's district and program in its country. Triggers forbid changing a country. Unique, check and protected foreign-key constraints. | PostgreSQL rejects the write |
| Audit | Registration, review and officer status changes write audit events in their transactions. Operator assignment changes write membership history. | An audit or history failure rolls back its associated change |

The client never decides its own access. Changing `?country=` or the `country` in a request body cannot widen what a user sees or writes: filters apply to an already scoped queryset, and writes are checked against the caller's memberships.

### 4.4 Django admin as an entry point

Every business role uses the standard Django admin, so the admin follows the same policy as the API:

- `CountryScopedAdmin` scopes changelists, object URLs, autocomplete and related-field choices to the user's countries, and scopes the sidebar filters too. An out-of-scope object ID gets Django's standard "doesn't exist" redirect.
- Staff with writable country assignments can open the registration form. Existing records are read-only outside review actions. Bulk delete is disabled. Registration, review and officer suspension go through custom admin forms and actions that call the domain operations.
- The user, group, country, configuration and reference-data editors are operator-only. Delegated operators can manage ordinary accounts only.

## 5. Country configuration and workflows

Each country has one `CountryConfig` row with typed fields:

| Setting | Westeros | Essos | Ulthos | Effect |
|---|---|---|---|---|
| `workflow` | `standard` | `standard` | `standard` | Must be a key in `countries/workflows.py`. An unknown key makes the country unavailable (fail closed). |
| `requires_approval` | `false` | `true` | `false` | New records start `pending` and wait for a country administrator. |
| `requires_verification_reference` | `false` | `false` | `true` | Registration requires a verification reference. |

The registration service reads the flags of the selected country to decide validation and the initial status. A pending record remains reviewable after the approval setting changes. Review records the current setting in the audit event.

| Change | What it takes |
|---|---|
| A fourth country with an existing workflow | Data only: the operator creates the country and its configuration on one admin form, then districts, programs and memberships. |
| A new small variation | One typed column with a safe default, read by the shared service, plus tests that other countries are unchanged. |
| A substantially different process | A workflow class registered under a new key, explicit new states through migrations, and country-owned detail tables if needed. See [reflection 2](TECHNICAL_DECISIONS.md#2-how-would-you-accommodate-a-country-introducing-a-substantially-different-operational-workflow). |

## 6. Writes: registration and review

```mermaid
sequenceDiagram
    autonumber
    actor Officer as Essos officer
    participant View as RecordListCreateView
    participant Ser as RecordCreateSerializer
    participant Svc as records.services.register
    participant DB as PostgreSQL

    Officer->>View: POST /api/v1/records/ (Bearer token)
    View->>View: authenticate, check user and record-write budgets
    View->>Ser: validate field shapes
    Ser->>Svc: register(actor, country, district, program, ...)
    Svc->>DB: lock the actor's user row (active?)
    Svc->>DB: lock the country among writable countries
    Note over Svc: unknown or foreign country → 403
    Svc->>DB: district and active program in this country
    Svc->>Svc: date ≤ today in country time zone,<br/>verification rule, status from config
    Svc->>DB: INSERT record, INSERT audit event (one transaction)
    Note over DB: composite FKs check district and program country
    Svc-->>View: record
    View-->>Officer: 201 with the record (pending)
```

Review (`POST /api/v1/records/{id}/approve/` or `/reject/`, or the admin actions) follows the same pattern. It locks the actor, then the record's country with `FOR NO KEY UPDATE`, then the record alone with `FOR UPDATE OF`. It then checks scope (`404`), authority (`403`), state (`409`) and the note (`400`), in that order, and commits the transition with its audit event. Officer suspension locks the actor, then the membership row alone. The documented order reduces deadlock risk for these operations. PostgreSQL race tests show one winner and one audit event per conflict.

## 7. Central dashboard and consolidation

```mermaid
flowchart LR
    HTML["HTML dashboard<br/>core/views.py"] --> REP["reporting/services.py"]
    API["GET /api/v1/dashboard/<br/>GET /api/v1/countries/{id}/dashboard/"] --> REP
    REP --> POL["countries/policy.py<br/>HQ permission or scoped country lookup"]
    REP --> SQL["Grouped, filtered COUNTs<br/>in PostgreSQL"]
```

- `lep_overview(user)` refuses any caller without the HQ permission. For HQ, it returns one row per active, configured country, including countries with zero records, plus totals that are the sum of the rows. The figures take one query after permission lookup.
- `country_report(user, country_id)` looks the country up within the caller's visible countries, then returns the totals, the rejected count, registrations in the last 30 days of the country's own calendar, and program and district breakdowns. After permission lookup, the service uses two queries. The first reads the country and its time zone. The second rechecks scope and combines all metric rows with `UNION ALL`, so headline counts, recent registrations and both breakdowns agree during a concurrent write.
- The metric definitions are constants in `reporting/services.py`. The pages, the OpenAPI descriptions, API.md and TECHNICAL_DECISIONS.md quote them, and a test checks that the documents match.
- Figures are counted live on every request. There is no cache, so a registration appears in the next response. The cache design is in [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md#dashboard-reporting).

Seeded sequence, verified in the browser, the API and an automated test: HQ reads 300/290/10 (registrations, active beneficiaries, pending reviews). It reads 301/290/11 after an Essos registration and 301/291/10 after an Essos administrator approves it. Westeros (120/120/0) and Ulthos (95/95/0) do not change.

## 8. Secure communication between the centre and countries

The prototype has one deployment, so "country-level components" are the country users and API clients working in their own countries. Communication with the centre is secured as follows:

- **Authenticated, short-lived credentials.** Clients obtain a 10-minute access token and a one-day refresh token. Refresh rotates the refresh token and blacklists the old one. Sign-out blacklists it as well. Authority is checked on every request, so deactivating an account or suspending a membership takes effect immediately.
- **Scoped by the same policy.** A country token can register and read only in its countries. It is refused on the HQ endpoint (`403`) and cannot see another country (`404`).
- **Demonstrated end to end.** An Essos officer registers a record over the API, and the LEP administrator's own token then reads the HQ dashboard reflecting it. `reporting/tests/test_acceptance.py` runs this with real tokens, including the country token's refusal on the HQ endpoint.
- **Abuse controls.** Shared Redis-backed budgets limit anonymous and authenticated requests, sign-in attempts, record writes and dashboard reads. One error envelope reveals no internals, and every API response is marked `no-store`.
- **Transport.** In production, TLS terminates at a proxy you control. With debug off, Django redirects HTTP to HTTPS and sends HSTS, and cookies are secure.

**Production design, not built.** Country systems would use their own machine identities: client-credential tokens over mutual TLS, unable to use browser sign-in and limited to their own country. A country that keeps its data in-country would push signed, idempotent aggregate snapshots to HQ (section 9).

## 9. Deployment and maintenance

### 9.1 Today and the first production step

```mermaid
flowchart LR
    LB["TLS proxy / load balancer<br/>serves /static/ from staticfiles/"] --> G1["Gunicorn process"]
    LB --> G2["Gunicorn process"]
    G1 --> PG[("Managed PostgreSQL<br/>backups, point-in-time recovery")]
    G2 --> PG
    G1 --> R[("Redis<br/>rate-limit counters")]
    G2 --> R
    CI["CI on every revision<br/>lint, migrate, deploy check,<br/>schema, rehearsal, tests 100%"] -. "release: migrate, collectstatic,<br/>roll processes" .-> G1
```

The proposed first production deployment serves every country centrally. A release takes a green revision, runs `migrate` once before new processes take traffic, runs `collectstatic`, and rolls the Gunicorn processes. Migrations follow expand, backfill, contract, so old and new processes can run side by side. CI already proves the parts: migrations on an empty PostgreSQL database (run twice), the drift check, the deployment check with production values, and Gunicorn serving with debug off.

### 9.2 When a country needs its own infrastructure

```mermaid
flowchart TB
    subgraph Central["Central region"]
        HQAPP["LEP platform"]
        HQDB[("PostgreSQL<br/>Westeros, Ulthos,<br/>Essos aggregates")]
        HQAPP --> HQDB
    end
    subgraph Essos["Essos region (example residency case)"]
        ESAPP["LEP platform<br/>same release"]
        ESDB[("PostgreSQL<br/>Essos beneficiary rows<br/>stay in country")]
        ESAPP --> ESDB
    end
    ESAPP -- "authenticated, idempotent aggregate<br/>snapshots with generation time" --> HQAPP
```

This is a future design, used only when regulation, connectivity or operations require it. The country runs the same release with its own database. HQ receives aggregates only and shows how fresh each country's figures are. The full answer to the deployment question is in [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md#1-how-would-you-deploy-and-maintain-this-application-across-westeros-essos-and-ulthos).

| Difference between countries | Approach |
|---|---|
| Regulatory (residency, retention) | An in-country deployment with aggregate snapshots to HQ. Retention rules would become typed configuration. |
| Infrastructure (connectivity, hosting) | The same release can run anywhere PostgreSQL runs. Snapshots are retryable and idempotent, so an outage delays figures without corrupting them. |
| Operational (rules, calendars) | Typed configuration and workflow keys. Each country's time zone governs its date rules and reporting window. |

## 10. Performance

| Technique | Where |
|---|---|
| Indexes led by country | Records by country and status, by country and registration date, and by country and program. Memberships by country and role. Audit events by country and time. See [ERD.md](ERD.md#4-indexes). |
| Fixed query counts | Record and directory lists, the dashboards and the business admin pages keep the same number of queries as data grows. Tests compare two data sizes. |
| Aggregation in the database | The database counts beneficiary rows. Python sums the per-country counts for HQ and arranges the grouped rows for the country reports. |
| Bounded pagination | 25 rows by default and at most 100. |
| Measured before claiming | The membership `(country, role)` index was kept after `EXPLAIN (ANALYZE, BUFFERS)` showed it helps selective role filters. A proposed `(user, is_active)` index was dropped because it changed nothing. |

API responses are never cached at the edge, because every response depends on the caller's identity and countries.

## 11. Changes to the starter application

The README lists the [changes to the starter](../README.md#10-changes-to-the-starter-application). In short: PostgreSQL, settings driven by environment variables, a custom user model, four domain apps alongside `core`, live role-aware dashboards, the REST API, a role-aware admin, CI with a coverage gate, and Gunicorn for shared environments. The project name, login and logout, the health check and the Bootstrap layout are unchanged.
