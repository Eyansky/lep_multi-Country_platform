# Technical decisions

Each entry records a decision that the current code implements, the alternatives considered and the trade-offs accepted. An entry is added when its feature is merged.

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

- PostgreSQL does the counting with grouped, conditional counts. The HQ overview takes one query. A country dashboard takes four: the scoped country lookup, the totals, and the program and district breakdowns. Tests check that these numbers stay the same as countries and records are added.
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
- Each operation runs in one transaction and takes its locks in a fixed order. It locks the acting account (`lock_active_user`) first. Operators lock that same row when they change an assignment, so a revocation or demotion settles before authority is checked. A review then locks the record's country with `SELECT … FOR NO KEY UPDATE`, which waits for an operator's deactivation or configuration change but does not block registrations, whose foreign-key checks take only a key-share lock. Last, it locks the target row alone with `SELECT … FOR UPDATE OF` that table. PostgreSQL cannot lock the nullable side of an outer join, and the review must not wait on the reviewer or reference rows. Every writer takes locks in the order actor, country, target, so two operations cannot deadlock on each other.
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
- Counters live in Redis when `REDIS_URL` is set. A CI test shows two separate connection pools using up one shared counter. Tests otherwise use an isolated in-memory cache. An unreachable Redis fails requests closed with `500` within two seconds.
- Client identity comes from the connecting peer. `X-Forwarded-For` and `X-Forwarded-Proto` are trusted only when `TRUSTED_PROXY_COUNT` says controlled proxies set them.
- Every API error, including unexpected ones, uses the `{"error": {"code", "message"}}` envelope with one fixed message per code. The log for an unexpected error keeps the exception type, route pattern, view, user ID and stack frames. It leaves out the exception message, because database errors quote values such as beneficiary references, and the path, query string, headers and body.
- With debug off, the secret key is mandatory, HTTPS is enforced except for the health check, cookies are secure, and the API documentation returns `404`. CI runs Django's deployment check with production values.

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

The proposed `(user, is_active)` index did not change the active-membership query's plan or its 12 shared buffer hits for a user with two assignments. The existing unique `(user, country)` index handled that lookup, so this PR omits the extra index.
