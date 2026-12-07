# Technical decisions

Each entry records a decision that the current code implements, the alternatives considered and the trade-offs accepted. Designs that were considered but not built are listed under [Designs not built](#designs-not-built). The answers to the assessment's four reflection questions are under [Engineering reflection](#engineering-reflection).

Related documents: [ARCHITECTURE.md](ARCHITECTURE.md), [ERD.md](ERD.md), [API.md](API.md) and [records.md](records.md).

## Application structure and tenancy

**Context.** One small team must serve headquarters and three countries now, with more to come. HQ needs consolidated figures, and each country must work without seeing another country's data.

**Decision.**

- One Django project, organized as a modular monolith. `core` holds the browser views and shared API components. `accounts` owns identity and country memberships, `countries` the countries, their configuration and the access policy. `records` owns reference data, beneficiary records and audit events, and `reporting` the dashboard figures. `ve_platform` holds settings and routing.
- A country is a tenant, and every country shares one PostgreSQL schema. District, program, beneficiary record, audit event and membership rows each carry a required country foreign key.
- Every entry point applies one policy module, `countries/policy.py`. It decides which countries a user can see (`visible_countries`) and write (`writable_countries`), and scopes any country-owned queryset (`scope_country_rows`) before filtering, ordering or pagination. The API views, the HTML dashboards, the reporting functions and the Django admin's `CountryScopedAdmin` all call it.
- Objects are looked up inside the caller's scope, so a record, country or membership outside it is indistinguishable from one that does not exist.

**Alternatives considered.**

- *A schema per country (for example `django-tenants`).* Stronger logical separation, but every migration runs once per schema, and HQ figures need queries across schemas.
- *A database per country.* The strongest separation and the natural answer to a data-residency law, but HQ reporting would then need synchronisation. This remains the path for a country that requires it (see [deployment](#1-how-would-you-deploy-and-maintain-this-application-across-westeros-essos-and-ulthos)).
- *Separate services per domain or per country.* Independent releases, but network calls and distributed transactions for a domain that fits in one transaction.

**Trade-offs.** HQ reporting is one grouped query and adding a country is a data change. In exchange, isolation depends on every entry point scoping its queries. The policy module, the scoped admin mixin, the tenant isolation matrix (`ve_platform/tests/test_tenant_isolation.py`) and the seven-operation acceptance table (`ve_platform/tests/test_api_acceptance.py`) control that risk. PostgreSQL row-level security would add a database backstop and is the first item for [another week](#4-if-you-had-another-week-to-work-on-this-solution-what-would-you-improve-and-why).

## Country access and roles

**Context.** The brief names three roles. One person can administer one country and work as an officer in another, and HQ must see everything without changing country data. Every role signs in to the Django admin.

**Decision.**

- A custom `accounts.User` model, declared before the first migration, keeps Django's authentication, groups and admin integration.
- A country role belongs to a `CountryMembership`: one row per user and country, with the role `country_admin` or `country_officer` and its own `is_active`. The database enforces both the uniqueness and the role values.
- The HQ role is the permission `countries.view_all_countries`, granted through the **LEP Administrators** group. A `post_migrate` handler creates the group and grants the permission idempotently in every environment.
- HQ is read-only. `writable_countries` returns no country for an HQ account, even when it also holds a local membership, so HQ takes precedence over local roles. The seeded `lep_admin` holds a Westeros officer membership to demonstrate this.
- A membership grants access only while the user, the membership and the country are active and the country has a recognised workflow configuration. Authority is read from the database on every request. A revoked membership or a deactivated account takes effect on the next request of every session and token.
- `is_staff` only admits a user to the admin site. It never selects users for the directory or the reports, and it grants no business authority.
- Account provisioning, groups, countries and configurations belong to the platform operator: a superuser, or staff with `accounts.provision_platform`. Delegated operators can manage only ordinary accounts and can grant only the read-only HQ group.

**Alternatives considered.**

- *A role and country column on the user.* This cannot represent a person who works in two countries.
- *A Django group per country and role.* The number of groups grows with countries times roles, and the country is encoded in a group name.
- *Object permissions (`django-guardian`).* Heavier than one membership table with a fixed set of roles.

**Trade-offs.** Each request spends a query or two on authority. The directory decision records the measured counts. In return, revocation takes effect immediately, without logout or token revocation lists.

## Country configuration and workflows

**Context.** Countries must vary without code branches for each country. The brief does not define real workflows, so three illustrative ones were chosen: Westeros registers records as active, Essos requires an administrator's approval, and Ulthos requires a verification reference.

**Decision.**

- Each country has one `CountryConfig` with typed fields: `workflow`, `requires_approval` and `requires_verification_reference`. Registration reads the flags of the selected country. No code compares country names or codes.
- `workflow` must be a key in the registry in `countries/workflows.py`. The registry currently holds one key, `standard`, which the three flag combinations share. A country whose key is missing or unrecognised grants no access (fail closed).
- The operator creates a country and its configuration on one admin form. `countries.services.save_country` saves the country inactive, then its configuration, then the requested activity, all in one transaction.
- A fourth country can be provisioned from data alone. The tests provision one with its own reference data and a working officer (`countries/tests.py`, `records/tests/test_admin.py`).

**Alternatives considered.**

- *A JSON configuration document.* It is flexible, but the database cannot validate it, the admin cannot offer typed fields, and migrations do not show its shape. It was deferred until a setting with no fixed shape exists.
- *A workflow class per country.* This duplicates behaviour that three flags express, and it gives a reviewer one more seam to understand for no new behaviour.
- *A rules engine or BPMN product.* Out of proportion to two flags.

**Trade-offs.** Flags suit small variations. A country with a genuinely different process needs a new workflow class and possibly new states, which is described in [reflection 2](#2-how-would-you-accommodate-a-country-introducing-a-substantially-different-operational-workflow). Keeping the registry to one key avoids an abstraction nothing exercises yet.

## Record integrity

**Context.** Country ownership decides who can see a record, so it must not depend on application code alone. The brief suggests reference, country, district, program, status and registration date.

**Decision.**

- Beneficiary references are 3–40 letters, digits or hyphens and unique within a country (`rec_country_ref_uniq`). Each country issues its own references, so the same reference may exist in two countries. A duplicate returns a field error, including when two registrations race.
- On PostgreSQL, composite foreign keys `(district_id, country_id)` and `(program_id, country_id)` guarantee that a record's district and program belong to its country. A trigger refuses any change of `country_id` on records, districts and programs. `records/migrations/0002_country_ownership.py` and `0003_immutable_country.py` hold the SQL, with reverse operations. The registration service checks the same relationships on every backend and returns friendly field errors.
- Check constraints limit the status to `pending`, `active` or `rejected` and require the reviewer and the review time to be set together. Countries, districts, programs and the users named on records are protected from deletion while referenced.
- Registration dates cannot be later than today in the country's time zone. Whitespace-only verification references count as missing.
- The verification reference is write-only. The API exposes only `has_verification_reference`, and the admin shows only whether one was provided. It is not unique, because the brief gives no rule for identifying one person across registrations.
- Each live write and its audit event commit in one transaction, and a failed audit write rolls the change back. The 300 seeded records are marked `is_imported` and have no audit events, so imports stay distinct from audited live work.

**Alternatives considered.**

- *Application-only ownership checks.* Simpler migrations, but a direct ORM write or a future code path could store an Essos program on a Westeros record.
- *A unique verification reference.* It would block double enrolment, but it invents an identity rule the brief does not give, and it would reject legitimate repeats such as a household reference.
- *An `inactive` status.* No operation produces it, so it was left out of the status constraint.

**Trade-offs.** The composite keys and triggers are PostgreSQL-specific. The SQLite quick-look path relies on the service's checks alone, and the README says so.

## API conventions and authentication

**Context.** The brief requires authenticated APIs between the central dashboard and country operations, sensible status codes and protection of sensitive data.

**Decision.**

- Browser users keep the starter's session login. API clients use short-lived JWTs (Simple JWT). DRF tries the JWT authenticator first, so a request without credentials receives `401` with `WWW-Authenticate` rather than `403`. Session-authenticated writes must send the CSRF token.
- Every route is versioned under `/api/v1/` and requires authentication by default. Lists use bounded page-number pagination (25 by default, at most 100), and unknown or repeated query parameters return `400` instead of being ignored.
- An object outside the caller's scope returns `404`, the same as an unknown ID. A visible object the caller may not act on returns `403`, and an action that the object's current state does not allow returns `409`. A registration for a country the caller cannot write returns `403` whether the country is foreign or unknown.
- Responses use explicit serializers. They never include passwords, verification references, email addresses or permission internals, and every API response is marked `no-store`.
- drf-spectacular generates the OpenAPI schema, which CI validates. Swagger UI is the only viewer, with self-hosted assets, and it is served only in debug mode.
- The secure-communication requirement is demonstrated with real credentials: a country user registers a record over the API, and the LEP administrator's own token then reads the HQ dashboard and sees it (`reporting/tests/test_acceptance.py`). The country token is refused on the HQ endpoint. Machine identities for country systems are a [design not built](#designs-not-built).

**Alternatives considered.**

- *DRF's database tokens.* They never expire and must be stored and revoked server-side.
- *OAuth 2.0 with an external identity provider.* The right production integration, but too heavy for a two-day prototype.
- *`403` for every refusal.* This would confirm that another country's record exists.
- *ReDoc alongside Swagger.* A second viewer of the same schema.

**Trade-offs.** Access tokens cannot be revoked before they expire. The [API security controls](#api-security-controls) entry explains why their lifetime is ten minutes and how per-request authority covers deactivation and suspension.

## Settings, serving and release

**Context.** The starter had one settings module with some environment values and no production serving path.

**Decision.**

- One `settings.py` reads every value through small functions in `ve_platform/env.py`, which tests call with different inputs. A local `.env` file fills only values the process environment does not already set. Invalid values stop start-up with a message.
- PostgreSQL 16 is the database for every shared environment and for CI. SQLite remains a quick look only. Docker Compose provides PostgreSQL and Redis for local development.
- Shared environments run Gunicorn behind a TLS-terminating proxy. `collectstatic` gathers project, admin and Swagger assets into `staticfiles/` for the proxy to serve. CI runs the deployment check with production values, starts Gunicorn with debug off, and checks the health probe and the HTTPS redirect.
- Migrations run once per release, before new processes take traffic. CI applies them to an empty PostgreSQL database twice and fails on missing migrations.

**Alternatives considered.**

- *Separate base, development and production settings modules.* Common, but environment differences would then hide in inheritance instead of documented variables.
- *Serving static files from Django with WhiteNoise.* One fewer moving part, but a proxy is required for TLS anyway, and it serves files more efficiently.
- *An application container image.* It is the natural next step for deployment, but Compose here provides only the backing services. The prototype is not expected to be production-ready.

**Trade-offs.** Production needs a proxy for TLS, static files and request-size limits. The README lists each of these duties.

## Dashboard reporting

**Context.** LEP headquarters needs to see what is happening across every country, and each country team needs to see what is happening in its own. The browser and the API must count the same records the same way, and neither may reveal figures for a country the caller cannot see.

**Decision.**

- Dashboards count stored records on every request. There are no hardcoded figures and no cache.
- Each metric has one definition. The dashboards, the [API reference](API.md#dashboards) and this table use the same wording:

| Metric | Definition |
|---|---|
| Registrations | All records that are not rejected. |
| Active beneficiaries | Records with status active. |
| Pending reviews | Records with status pending. |
| Rejected | Records with status rejected. |
| Registrations in the last 30 days | Registrations dated within the last 30 days in the country's time zone, including today. |

- PostgreSQL does the counting with grouped, conditional counts. The HQ overview takes one query. After permissions are loaded, a country dashboard takes two queries. The scoped lookup supplies the time zone. A single `UNION ALL` statement rechecks scope and returns totals, the recent count and the program and district breakdowns. Separate count queries could see different committed registrations within one response. Tests check that these numbers stay the same as countries and records are added.
- The HQ overview lists every active, configured country, ordered by name. Countries without records show zeros. The totals are the sum of the country rows, so they always agree. Inactive and unconfigured countries are left out.
- The 30-day window follows the country's own calendar. It covers today in the country's time zone and the 29 days before, compared with each record's registration date.
- The browser pages and the API call the same functions in `reporting/services.py`, which apply the country policy before counting. The HQ overview refuses any caller without the LEP administrator permission. A country report looks the country up within the caller's visible countries, so an unavailable country returns the same "not found" as an unknown one.

**Alternatives considered.**

- *Counting pending registrations as beneficiaries.* This matches the brief's illustrative Essos figure of 85, but a registration that is still awaiting review is not an approved beneficiary. The dashboards show registrations (85) next to active beneficiaries (75) instead.
- *A short-lived cache for each country.* Reads would be faster under load, but the cache adds invalidation paths and a window in which HQ and country figures can disagree. At the prototype's data volume, live grouped counts are fast enough.
- *Pre-aggregated statistics tables.* Reads would stay constant as volumes grow, but every registration and review would have to keep a second copy of the counts in step. The prototype does not need this.

**Trade-offs.** Every dashboard request reads the record table. The figures are exact and easy to verify, but the database load grows with dashboard traffic. Measure the dashboard queries at realistic volumes before adding a cache or new indexes for them.

**Future cache design.** If dashboard traffic requires a cache:

1. Authorize first. Resolve the caller's visible countries before any cache lookup, so the cache never decides access.
2. Cache by country, keyed by country ID and a metric version, never by user.
3. Invalidate after commit. Registration and review operations schedule invalidation with `transaction.on_commit`, so a rolled-back write cannot clear or refill an entry.
4. Keep `generated_at` in the cached payload so clients can see how old the figures are.

Shared rate-limit counters do not depend on this design.

## Scoped user directory

**Context.** LEP headquarters and country administrators need to see who works in their countries, and in what role, before they can manage assignments. One person can hold different roles in different countries. Showing a user in one country must not reveal what that user does elsewhere, including through counts or filters.

**Decision.**

- `GET /api/v1/users/` and the admin membership directory share one access rule, `can_view_directory` in `countries/policy.py`. LEP administrators and accounts with an active administrator membership in an active, configured country may read the directory. Officers may not.
- People are selected only through membership rows in the caller's directory scope: every active, configured country for HQ, and the administered countries for a country administrator. Staff status, superuser status and accounts without memberships never select anyone.
- The same scoped membership rows select the people, produce the count and fill each person's `memberships` list. The count is one per person, and no membership outside the caller's scope is returned or counted.
- The `country`, `role` and `membership_active` filters must match one membership row. Matching them across different rows would let a filter for Essos officers return someone who is an Essos administrator and a Westeros officer, revealing the Westeros role. The account's own `is_active` is a separate filter.
- Responses carry the user ID, username, display name, account activity and scoped memberships with their IDs. Membership IDs identify the assignment that a country administrator acts on. Email addresses are left out because no directory task needs them, and credentials, staff flags, groups and permissions are never serialized.
- Only the user fields in the response are loaded, so password hashes, email addresses and privilege flags are never read. The number of queries stays the same whatever the directory's size: two to load the caller's permissions, one more for a country administrator to confirm an active administrator assignment, then the count, the page of users and one prefetch of their scoped memberships. That is five queries for HQ and six for a country administrator, and the tests check these numbers.

**Alternatives considered.**

- *Listing every account for HQ.* This would include the platform operator and other privileged accounts that have no business role. The directory is a business view, so it follows memberships.
- *Filtering users through a join on all their memberships.* This is simpler to write, but it matches filters across different countries and can return duplicate rows, which changes the count.
- *Including email.* Contact details would help in a real deployment, but the prototype has no messaging feature, so the field adds disclosure without a use.

**Trade-offs.** Directory filtering uses membership subqueries to keep scope and counts exact. The `(country, role)` index reduces the work for selective role filters. The query planner's choice depends on the distribution of roles. [Directory index measurement](#directory-index-measurement)

## Country operations

**Context.** Essos registrations wait for an administrator's approval, and country administrators must be able to suspend and reactivate their officers. These are the only business writes after registration. They must be correct when two people act at once and when access changes mid-request, and the audit trail must match what happened.

**Decision.**

- Each operation is one domain function: `review_record` in `records/services.py` and `set_officer_membership_active` in `accounts/services.py`. The API endpoints, the admin bulk actions and the record page's review panel all call it, so validation, authority and audit cannot drift between entry points.
- Each operation runs in one transaction and takes its locks in a fixed order. It locks the acting account (`lock_active_user`) first. Operators lock that same row when they change an assignment, so a revocation or demotion settles before authority is checked. A review then locks the record's country with `SELECT … FOR NO KEY UPDATE`, which waits for an operator's deactivation or configuration change but does not block registrations, whose foreign-key checks take only a key-share lock. Last, it locks the target row alone with `SELECT … FOR UPDATE OF` that table. PostgreSQL cannot lock the nullable side of an outer join, and the review must not wait on the reviewer or reference rows. Taking the actor lock first and the target lock last reduces deadlock risk in the tested operations.
- Authority and state are checked again after the locks. The checks run in a fixed order: a target outside the caller's scope is not found (`404`). A visible target the caller does not administer is refused (`403`). A target in the wrong state is an invalid transition (`409`). Request validation, such as the review note, comes last. A caller who may not act therefore learns nothing from validation messages.
- Reviews never consult the current approval rule. The rule decided the record's first status at registration. A pending record can still be reviewed after the country stops requiring approval, and the audit event records the rule at review time. Active and rejected records are final.
- The optional review note is stored only in the review's audit metadata. The record schema stays unchanged, and the note is never exposed in record responses. The admin record page reads the latest review event to show it, and admin reviews and suspensions also write Django's `LogEntry`, so each object's **History** page lists them.
- The API rejects any review body field other than `note`, so a mistyped field cannot silently drop a reason. Bulk rejection in the admin goes through a confirmation page, like Django's delete confirmation, because rejection is final. Approval stays one step.
- The review response is read back after the commit without re-applying the caller's scope. The operation has already authorized the caller, and re-scoping could turn a committed review into an error if access changed in between.
- Officer suspension changes one membership's activity. It never touches the person's other memberships, account status, groups or permissions, so an LEP administrator with a suspended local officer role keeps HQ read access. Only another person's officer membership in a country the caller administers can change.
- Each change writes one audit event in the same transaction. Membership changes also write a `MembershipChange` row, so a membership's history lists operator provisioning and local suspensions together. If the audit write fails, the whole change rolls back.
- Record responses expose the reviewer as `{id, username}`. The username is annotated in the record query, so list and detail remain one query and the reviewer's account row is never loaded.

**Alternatives considered.**

- *A status field editable in the admin change form.* This is simple, but it bypasses the locked operation, the authority checks and the audit event, and it allows final states to be edited.
- *A note column on the record.* It is easy to display, but it puts free text on an operational row that every list query reads. Audit metadata keeps the reason with the decision.
- *Using the operator's assignment editor for suspensions.* Operators already edit memberships, but a country administrator must not be able to change roles, add assignments or touch other countries. A narrow operation limits them to the one allowed change.
- *Returning `404` for every refusal.* This hides more, but administrators and HQ can already see the records and memberships they are refused, so `403` describes the refusal honestly without disclosing anything new.

**Future work.** `AuditEvent` lives in the `records` app, so the membership operation in `accounts` depends on `records`. Moving the model to a shared audit module, with a state-only migration that keeps the table, would remove that dependency.

**Trade-offs.** Bulk admin actions run one transaction per row, so a mixed selection can partly succeed. The message reports how many succeeded and how many were skipped instead of refusing the whole batch. Locking the actor's row serializes one person's concurrent writes, which is acceptable at this volume.

## API security controls

**Context.** API clients sign in with tokens, and the assessment asks for rate limiting and production-ready settings. A stolen or replayed credential, a credential-guessing client and a misconfigured deployment are the main risks. The controls must hold across several application processes and leave useful evidence when something fails.

**Decision.**

- Access tokens last 10 minutes and refresh tokens one day. Each refresh returns a new refresh token and blacklists the one sent (simplejwt's blacklist app), so a copied refresh token works at most once. Sign-out blacklists the refresh token. An access token is not revoked by sign-out: it stays valid until it expires, which is why its lifetime is short. Authority is still evaluated on every request, so deactivating an account or suspending a membership takes effect on the next request of every token the person holds, and an inactive or deleted account cannot refresh.
- Token obtain, refresh and sign-out share one budget of 5 requests per minute per client IP. It counts every request to those routes, including failed sign-ins.
- Route budgets add to the global ones instead of replacing them. A table test pins every route's budgets: anonymous 30 per minute per IP, user 120 per minute, record writes 30 per minute and dashboards 60 per minute per account.
- Counters live in Redis when `REDIS_URL` is set. A CI test shows two separate connection pools using up one shared counter. Tests otherwise use an isolated in-memory cache. An unavailable Redis causes throttled requests to fail closed with `500`. Connect and read timeouts are each two seconds.
- Client identity comes from the connecting peer. `X-Forwarded-For` and `X-Forwarded-Proto` are trusted only when `TRUSTED_PROXY_COUNT` says controlled proxies set them.
- Every API error, including unexpected ones, uses the `{"error": {"code", "message"}}` envelope with one fixed message per code. The log for an unexpected error keeps the exception type, route pattern, view, user ID and stack frames. It leaves out the exception message, because database errors quote values such as beneficiary references, and the path, query string, headers and body.
- With debug off, startup requires a signing key and rejects both public development values, HTTPS is enforced except for the health check, cookies are secure, and the API documentation returns `404`. CI runs Django's deployment check with production values.

**Alternatives considered.**

- *Long-lived access tokens with a server-side denylist.* Immediate revocation everywhere, but every request would pay for a lookup, and per-request authority checks already cover the cases that matter here: deactivation and suspension.
- *Edge-only rate limits.* The edge cannot see which account makes a request, so per-account and per-route budgets need the application. Edge limits are still recommended in front of it.
- *Logging the full exception.* More convenient to debug, but it would copy beneficiary references and possibly credentials into log storage that has weaker controls than the database.
- *Advertising a request body limit through Django settings.* Django's limit does not cover DRF's streamed JSON parsing, so the claim would be untrue. The limit belongs at the proxy.

**Trade-offs.** Throttle counters are read and written as separate cache operations, so concurrent requests can overshoot a budget slightly. Authentication and route-level permission run before the budgets, so requests refused at that point are never counted. Those refusals are cheap and reveal nothing, and the edge limits cover floods. Refusals decided inside an operation, such as a review outside the caller's countries, are counted. Refresh and sign-out lock the refresh token's row, so two simultaneous uses of one refresh token cannot both succeed (see below).

**Future work.** Per-account sign-in lockout with notification, refresh-token families that revoke every descendant when a spent token is replayed, machine identities for service clients, and structured logs with request IDs.

## Concurrency and isolation

**Context.** Tenant data must stay separate for every kind of caller and every entry point. Two people acting at once must not produce two outcomes. Tests for each feature cover each operation on its own; this section records the evidence that cuts across features and the fixes it led to.

**Decision.**

- Competing writes are tested on PostgreSQL with requests that start together on separate connections (the `race` fixture in `conftest.py`, used in `ve_platform/tests/test_concurrency.py`):
  - Duplicate registrations give one `201` and one `400` duplicate-reference error.
  - An approval racing a rejection gives one `200` and one `409`, and the record keeps the winner's decision.
  - Two suspensions of one officer give one `200` and one `409`.
  - Each race writes exactly one audit event, and the losing request changes nothing.
- Refresh and sign-out lock the outstanding row on PostgreSQL before checking the blacklist again. Both refuse a token whose outstanding row is missing. A controlled test holds the row lock while a second request starts and verifies that the second request refuses the token after the first commits.
- The seeded API matrix checks exact record and directory results across pages, including foreign-country filters and nested memberships. The admin matrix checks rendered row links and country choices. The bulk rejection test verifies the confirmation page and the committed change for a selection that includes a foreign record. Additional cases exercise deactivation, reactivation and a signed-in account with no assignments.
- `ve_platform/tests/test_role_changes.py` changes one account's roles through the operator's user form and the officer actions. After each change, the same browser session and the same access token see it on their next request.
- Registration dates are checked at the country's local midnight with `time-machine`, in one time zone behind UTC and one ahead of it.
- The `(country, role)` index helps the directory count and page queries when the requested role is selective. The migration test checks the index exists and has the expected columns. [Directory index measurement](#directory-index-measurement)
- Query counts for the API lists, reports and business admin pages are compared at two data sizes. The admin changelist budgets on PostgreSQL are 11, 9 and 8 queries for HQ and 21, 19 and 11 for an Essos administrator, in records, memberships and countries order.
- The admin's related list filter is applied even when only one country is in scope. Django drops a filter that has a single choice, and the requested value with it, so a filter for another country listed every row in scope instead of none.
- `scripts/rehearse` checks that both databases are empty before applying migrations in CI. It verifies the second seed, matching HTML and API totals, and the rate limit in a dedicated burst. SQLite serves as a quick look. Locking and concurrency evidence comes from PostgreSQL.

**Alternatives considered.**

- *Serializable transactions instead of row locks.* PostgreSQL would detect the same conflicts. But every caller would then need retry logic, and the client would see a serialization failure instead of a `409`.
- *Race tests that wait with sleeps.* The barrier starts requests together on separate connections. The controlled row-lock tests verify what happens after a request actually reaches a lock held by another transaction.

**Trade-offs.** The race tests need PostgreSQL. The barrier tests accept either winner and check the saved outcome and audit attribution. The controlled row-lock tests fix the order for the refresh, registration and review paths. Country administrators spend extra queries on checking local authority on each request.

### Directory index measurement

On PostgreSQL 16.16, a disposable database held 15,000 synthetic active memberships per country and two additional assignments for the caller. One run gave 600 users per country the administrator role. A second run gave it to 60. After `ANALYZE`, the Essos administrator used a bearer token to request `/api/v1/users/?country=<essos_id>&role=country_admin`. The count, first page and membership prefetch statements came from that request. Each timing is the median of five warm `EXPLAIN (ANALYZE, BUFFERS)` executions with default planner settings. The test removed the index inside a disposable transaction and rolled the removal back afterward.

| Administrators per country | Endpoint query | Shared buffer hits without / with index | Median execution time without / with index |
|---|---|---|---|
| 600 | Count | 818 / 818 | 12.71 / 13.46 ms |
| 600 | First page | 818 / 818 | 14.17 / 13.49 ms |
| 60 | Count | 818 / 653 | 12.03 / 11.10 ms |
| 60 | First page | 818 / 653 | 13.09 / 13.72 ms |

PostgreSQL chose the composite index for the count and page queries in the 60-administrator fixture. Both recorded 165 fewer shared buffer hits. At 600 administrators, PostgreSQL chose the existing country foreign-key index, and both plans recorded the same buffer hits. The prefetch used 61 shared buffer hits in both fixtures with either index configuration. These measurements support retaining the composite index for selective lookups.

The proposed `(user, is_active)` index did not change the active-membership query's plan or its 12 shared buffer hits for a user with two assignments. The existing unique `(user, country)` index handled that lookup, so the schema omits the extra index.

## Designs not built

These were considered and deliberately left out of the prototype. Each one has a design, so it can be built when a requirement calls for it.

- **Open-ended country settings.** A validated JSON field on `CountryConfig`, added only when a setting has no fixed shape. Until then, typed columns are validated by the database and shown in migrations.
- **A second workflow class.** Registering a distinct process under its own key, as described in [reflection 2](#2-how-would-you-accommodate-a-country-introducing-a-substantially-different-operational-workflow). No country needs one yet, so the registry holds one key.
- **Machine identities for country systems.** A service account per country system that cannot use browser sign-in. It would authenticate with client credentials over mutual TLS and read or send only its own country's data. The prototype demonstrates the same boundary with user tokens.
- **Aggregate snapshots from country deployments.** For a country whose data must stay in-country: signed, idempotent pushes of aggregate figures to HQ, each with a generation time that the HQ dashboard shows as freshness.
- **Audit immutability.** A PostgreSQL trigger that rejects `UPDATE` and `DELETE` on audit events. Today no code path updates or deletes an audit row, and the admin does not expose audit events, but the database does not forbid it.
- **A dashboard cache.** Authorize first, cache per country, invalidate after commit. See [Future cache design](#dashboard-reporting).
- **Row-level security.** PostgreSQL policies on country-owned tables keyed on the request's visible countries, as a backstop beneath application scoping.

## Engineering reflection

### 1. How would you deploy and maintain this application across Westeros, Essos and Ulthos?

**Start with one central deployment.** The prototype runs as one Django application on one PostgreSQL database, and that is how I would start production. CI already gates every revision: lint, migrations on an empty PostgreSQL database, migration drift, the deployment check with production values, schema validation, a setup rehearsal, a Gunicorn smoke test and the full suite at 100% coverage. A release would build one artifact from a green revision and promote it unchanged from staging to production. Environment variables are the only difference between environments.

- **Runtime.** Gunicorn processes sit behind a TLS-terminating proxy that serves the collected static files, enforces request-size limits and applies coarse per-IP limits. A shared Redis holds the request-limit counters, so every process enforces the same budgets.
- **Database.** Managed PostgreSQL with automated backups and point-in-time recovery. The backups are only trusted once restores are rehearsed on a schedule, into a scratch database, using the same migrate-and-verify checks CI runs.
- **Schema changes.** Each release runs `migrate` once, before new processes take traffic. Migrations follow expand, backfill, contract: add nullable columns or new tables first, deploy code that writes both shapes, backfill in batches, then remove the old shape in a later release. Old and new processes can then run side by side during a rolling deploy. Large indexes would be built concurrently.
- **Per-country operations.** Adding or pausing a country is a data change: a country with its configuration, then its reference data and memberships. Deactivating a country removes access on the next request. Each country's time zone governs its date rules and reporting window, so countries keep their own calendars on one platform.

**When a country needs its own infrastructure.** A residency law, unreliable connectivity or a separate operating team would justify it, for that country only. It would run the same artifact in-country, with its own database, and keep beneficiary rows there. HQ would receive authenticated, idempotent aggregate snapshots, each carrying its generation time, and the HQ dashboard would show how fresh each country's figures are. This is a future design. The prototype has one deployment, and its HQ overview reads live rows.

### 2. How would you accommodate a country introducing a substantially different operational workflow?

I would first separate what every country shares from what may vary. Tenant isolation, authentication, the audit trail, the integrity constraints and the API contract are shared and cannot change per country.

1. **A small variation**, such as another required field or a different starting status, becomes a typed flag on `CountryConfig` with a default that keeps every existing country's behaviour. The registration service reads it, and a test pins the unchanged behaviour of the other countries, as the current tests do for the three existing combinations.
2. **A distinct process**, such as two-stage review with a field visit, becomes a workflow class registered under a new key in `countries/workflows.py`. The class decides validation, the initial status and the allowed transitions. The country's `workflow` then points to the new key. Shared operations keep their locking, authority checks and audit events.
3. **New states or data** arrive through migrations. The status constraint gains explicit new values, and country-owned detail tables, keyed to the record and its country, hold data that only that process needs. The existing columns are not overloaded.
4. **Records already in progress** need an explicit rule. Today, a pending record can still finish review after its country stops requiring approval, and a test covers that. A new workflow would get the same treatment: a data migration or a documented rule for each in-flight state, with a test for each one.

Each step comes with tests that the unchanged countries still behave exactly as before.

### 3. What are the biggest architectural or technical risks in your implementation?

| Risk | Evidence in this build | Residual risk |
|---|---|---|
| **Missing scoping in a new entry point.** Shared-schema tenancy is only as safe as every query. | One policy module and one admin mixin. Out-of-scope objects return `404`. A matrix test runs every API operation and its admin equivalent as HQ, officer, administrator, mixed-role, inactive and unassigned users, and checks rows, counts, filters, pagination and nested memberships. Unknown query parameters are refused, so a typo cannot silently widen a list. | A future view that skips the policy would pass review only if a test caught it. PostgreSQL row-level security would make that defect visible instead of a leak. |
| **Configuration changes during live work.** | Registration and review lock the country row, so they wait for an operator's change to the country or its configuration. Pending records can still finish review after the approval rule changes, and the audit event records the rule in force. Countries without a recognised workflow grant no access. | Flags can multiply. A distinct process should become a workflow class, not a fifth flag. |
| **Cross-table ownership.** | Composite foreign keys keep a record's district and program inside its country, and triggers forbid changing a country. A direct ORM write with a mismatched program raises `IntegrityError` in a test. | These guarantees exist only on PostgreSQL. Audit events identify their target by type and ID, not by a foreign key, and are not protected against updates in the database. |
| **Concurrent writes.** | Duplicate registrations, competing reviews and competing suspensions are raced on separate PostgreSQL connections: each race has one winner, one audit event and a clean error for the loser. Locks are taken in one order to avoid deadlocks. | Rate-limit counters can overshoot slightly under bursts. Locking the actor serializes one person's writes, which is fine at this volume. |
| **Deployment availability.** | Health probe exempt from the HTTPS redirect. Fail-closed limits: if Redis is unreachable, rate-limited requests return `500`. Socket timeouts apply per operation. | One database and one deployment are single points of failure. Redis becomes a hard dependency of the API. Backups and restore drills are a deployment responsibility the prototype does not include. |

The first risk is the largest, because a defect there exposes another country's beneficiaries without any error.

### 4. If you had another week to work on this solution, what would you improve and why?

In priority order, by the size of the risk each one removes:

1. **PostgreSQL row-level security** on country-owned tables. It turns an application scoping defect from a cross-country leak into an empty result, which addresses the largest risk.
2. **Service identities for country systems.** Client-credential authentication over mutual TLS, plus idempotent aggregate snapshots with freshness timestamps. The brief asks for secure communication between the centre and country components, and today that is shown with user tokens.
3. **Audited corrections and audit immutability.** Records cannot be edited after registration, so mistakes need a controlled correction path with a reason and history. A database trigger should make audit events append-only.
4. **Operational observability.** Structured logs with request IDs, plus per-country metrics for latency, errors and rate limiting. Without them, operators cannot tell which country is affected without database access.
5. **A second workflow class with a migration of in-flight records.** This would prove the extension point in reflection 2 with code and tests instead of a description.
6. **Load tests for the dashboards and lists** at realistic volumes, to decide with measurements whether the cache design or new indexes are needed.
7. **Per-account sign-in protection.** Lockout with notification, and refresh-token families that revoke every descendant when a spent token is replayed.
