# LEP API reference

Use `/api/v1/` with JSON requests and responses. Paths end in a slash. IDs are integers, dates use `YYYY-MM-DD`, and record creation timestamps use UTC. Every API response, including tokens and errors, is sent with never-cache headers (`Cache-Control: max-age=0, no-cache, no-store, must-revalidate, private`), so browsers and shared caches do not keep beneficiary data or credentials.

## Authentication and roles

`POST /api/v1/auth/token/` accepts a Django username and password. It returns an `access` token valid for 10 minutes and a `refresh` token valid for one day (`JWT_ACCESS_MINUTES` and `JWT_REFRESH_DAYS` change these). Send `Authorization: Bearer <access>` for protected requests. When the access token expires, the API returns `401` with `token_not_valid`. Send the refresh token to `POST /api/v1/auth/token/refresh/` to receive a new pair and blacklist the refresh token you sent. On PostgreSQL, if two requests refresh the same token at once, one receives a new pair and the other gets `401`. To sign out, send the refresh token to `POST /api/v1/auth/token/blacklist/`. Both endpoints return `401 token_not_valid` for a refresh token whose outstanding record is missing or blacklisted. Token obtain, refresh and sign-out share one budget of 5 requests per minute per client IP.

Signing out stops the refresh token, not access tokens already issued. Those keep working until they expire, at most 10 minutes later. Access is still checked on every request: deactivating an account refuses its existing access tokens and its refresh tokens at once, and suspending a membership removes that country from the next request of every token the person holds.

```bash
BASE=http://127.0.0.1:8000/api/v1
curl -sS "$BASE/auth/token/" -H 'Content-Type: application/json' \
  --data '{"username":"westeros_officer","password":"<demo password>"}'
# {"refresh":"<refresh 1>","access":"<access 1>"}
curl -sS "$BASE/auth/token/refresh/" -H 'Content-Type: application/json' \
  --data '{"refresh":"<refresh 1>"}'
# {"access":"<access 2>","refresh":"<refresh 2>"}
curl -sS "$BASE/auth/token/refresh/" -H 'Content-Type: application/json' \
  --data '{"refresh":"<refresh 1>"}'
# 401 {"error":{"code":"token_not_valid","message":"The token is invalid or expired."}}
curl -sS "$BASE/auth/token/blacklist/" -H 'Content-Type: application/json' \
  --data '{"refresh":"<refresh 2>"}'
# {}
```

A sixth request to any token route within the same minute receives `429` with a `Retry-After` header.

```json
{"error": {"code": "throttled", "message": "Request limit reached. Try again after the indicated wait."}}
```

A signed-in Django browser session also works. Send the current `csrftoken` cookie value as `X-CSRFToken` on session-authenticated writes.

Country officers and country administrators can read and register records in their active, configured assignments. LEP administrators can read across active, configured countries, and only they can read the consolidated dashboard. Every account can read the dashboard of each country it can see. LEP administrators and country administrators can read the user directory; country officers cannot. Only country administrators can approve or reject pending records and suspend or reactivate officer memberships, and only in the countries they administer. The `lep_admin` role takes precedence over local roles. A signed-in account without a business assignment sees empty lists. Role and country activity are evaluated on each request.

## Endpoints

| Method and path | Response |
|---|---|
| `POST /api/v1/auth/token/` | `200` with `access` and `refresh`. Inactive accounts and bad credentials receive the same `401`. |
| `POST /api/v1/auth/token/refresh/` | `200` with a new `access` and `refresh`. The refresh token sent is blacklisted. A spent, revoked or expired refresh token receives `401` `token_not_valid`; an inactive or removed account receives `401` `authentication_failed`. |
| `POST /api/v1/auth/token/blacklist/` | `200` with `{}`. The refresh token can no longer be used. A spent or invalid token receives `401`. |
| `GET /api/v1/countries/` | `200` with a paginated list of `id`, `code`, `name` and `my_role`. Role values are `lep_admin`, `country_admin` and `country_officer`. |
| `GET /api/v1/countries/{id}/` | `200` with the list fields plus `is_active`, `timezone`, `currency`, and `config` containing `workflow`, `requires_approval` and `requires_verification_reference`. |
| `GET /api/v1/records/` | `200` with paginated records in scope. |
| `POST /api/v1/records/` | `201` with the newly registered record. The record and its audit event commit together. |
| `GET /api/v1/records/{id}/` | `200` with a single visible record. |
| `POST /api/v1/records/{id}/approve/` | `200` with the record, now `active`, and its reviewer. Administrators of the record's country only. |
| `POST /api/v1/records/{id}/reject/` | `200` with the record, now `rejected`, and its reviewer. Administrators of the record's country only. |
| `GET /api/v1/dashboard/` | `200` with consolidated totals and one row per active country. LEP administrators only. Other accounts receive `403`. |
| `GET /api/v1/countries/{id}/dashboard/` | `200` with one visible country's totals, rejected count, registrations in the last 30 days, and program and district breakdowns. |
| `GET /api/v1/users/` | `200` with a paginated list of people in the caller's directory and their memberships in the caller's countries. LEP and country administrators only. Country officers receive `403`. |
| `POST /api/v1/memberships/{id}/suspend/` | `200` with the officer membership, now inactive. Administrators of the membership's country only. |
| `POST /api/v1/memberships/{id}/reactivate/` | `200` with the officer membership, now active. Administrators of the membership's country only. |

The country, record and user lists return `count`, `next`, `previous`, and `results`. `count` covers the full authorized result set after filtering. `page` starts at 1 and invalid or unavailable pages return `404`. `page_size` defaults to 25, caps at 100, and falls back to 25 for invalid values. Country list results are ordered by name. Each list accepts only its documented query parameters. An unknown or misspelled parameter, such as `statuss`, returns `400` with a `details` entry for that parameter instead of an unfiltered list. A parameter sent more than once, such as `?status=active&status=pending`, also returns `400` instead of applying only one of the values.

### Access by role

The seeded demo gives these results for the four accounts that cover each kind of access. `mixed_role` administers Essos and is an officer in Westeros. `lep_admin` also holds a Westeros officer assignment, but its HQ role takes precedence and stays read-only. `ve_platform/tests/test_api_acceptance.py` makes these requests with real tokens and checks this table against them.

| Operation | `lep_admin` | `essos_admin` | `essos_officer` | `mixed_role` |
|---|---|---|---|---|
| `GET /api/v1/countries/` | 200: Essos, Ulthos, Westeros | 200: Essos | 200: Essos | 200: Essos, Westeros |
| `GET /api/v1/countries/{id}/` for Westeros | 200 | 404 | 404 | 200 |
| `GET /api/v1/records/` | 200: 300 records | 200: 85 records | 200: 85 records | 200: 205 records |
| `POST /api/v1/records/` | 403 in Essos | 201 in Essos | 403 in Westeros | 201 in Westeros |
| `GET /api/v1/dashboard/` | 200 | 403 | 403 | 403 |
| `GET /api/v1/countries/{id}/dashboard/` for Essos / Westeros | 200 / 200 | 200 / 404 | 200 / 404 | 200 / 200 |
| `GET /api/v1/users/` | 200: 10 people | 200: 4 people | 403 | 200: 4 people |
| `POST /api/v1/records/{id}/approve/` for a pending Essos record | 403 | 200 | 403 | 200 |
| `POST /api/v1/memberships/{id}/suspend/` then `/reactivate/` for `regional_officer` in Essos | 403 / 403 | 200 / 200 | 403 / 403 | 200 / 200 |

A refused registration, review or membership change leaves the records, memberships and audit events unchanged.

An account with no assignment receives empty country and record lists. It gets `403` for the HQ dashboard, the directory, registration and officer changes, and `404` for country details, country dashboards and reviews. While an account is inactive, authenticated API requests receive `401` and Django admin redirects to sign-in. Reactivating the account restores access with any session or token that is still valid. `ve_platform/tests/test_tenant_isolation.py` covers these transitions.

### Record filters

| Query parameter | Effect |
|---|---|
| `country`, `program`, `district` | Filter by ID within the caller's scope. A valid foreign ID yields no matching records. |
| `status` | Filter by `active`, `pending` or `rejected`. |
| `registered_after`, `registered_before` | Inclusive lower and upper dates. Invalid or inverted ranges return `400`. |
| `search` | Case-insensitive prefix of the beneficiary reference. |
| `ordering` | `registration_date`, `-registration_date`, `created_at` or `-created_at`. Defaults to `-registration_date`, with the ID breaking ties in the same direction. |

### Registration fields

Send `country`, `district`, and `program` as integer IDs. The district and active program must belong to the selected country. Send `beneficiary_reference` as 3–40 letters, digits or hyphens. It must be unique within the country. Send `registration_date` as today or an earlier date in the selected country's timezone. Send `verification_reference` as a string of at most 64 characters when the country requires one.

The workflow sets the status. The seeded Westeros and Ulthos workflows create active records, while Essos starts pending. Ulthos requires a verification reference. Submitted status and attribution fields are ignored. Responses expose `has_verification_reference` as a boolean. The raw verification reference is write-only.

## Try it with the seeded demo

Run the README's `seed_demo` setup and start the development server. Open `/api/v1/docs/` and execute **Obtain a token pair** using `westeros_officer` and its demo password. Copy the `access` value to **Authorize → jwtAuth**. Set `ACCESS` to that token for the requests below, or execute the same operations in Swagger UI.

The country and record lists supply the IDs you need. Pick a district and an active program from a Westeros fixture. Use a fresh beneficiary reference if you repeat the walkthrough.

```bash
BASE=http://127.0.0.1:8000/api/v1
curl -sS "$BASE/countries/" -H "Authorization: Bearer $ACCESS"
curl -sS "$BASE/records/?search=DEMO-WES-&page_size=1" -H "Authorization: Bearer $ACCESS"

# Substitute IDs from the API responses.
COUNTRY=1
DISTRICT=1
PROGRAM=1
curl -i "$BASE/records/" \
  -H "Authorization: Bearer $ACCESS" -H 'Content-Type: application/json' \
  --data "{\"country\":$COUNTRY,\"district\":$DISTRICT,\"program\":$PROGRAM,\"beneficiary_reference\":\"WES-API-001\",\"registration_date\":\"2026-01-01\"}"
```

A successful `201` response looks like this.

```json
{
  "id": 301,
  "beneficiary_reference": "WES-API-001",
  "country": {"id": 1, "code": "WES", "name": "Westeros"},
  "district": {"id": 1, "name": "Central"},
  "program": {"id": 1, "name": "Food Assistance"},
  "status": "active",
  "registration_date": "2026-01-01",
  "has_verification_reference": false,
  "reviewed_by": null,
  "reviewed_at": null,
  "created_at": "2026-12-07T10:00:00.123456Z"
}
```

Repeat the POST with a different country's ID and the same officer token. The response is `403`, and the attempt leaves the record and audit counts unchanged.

```json
{"error": {"code": "permission_denied", "message": "You do not have permission to perform this action."}}
```

Use `lep_admin` to obtain a separate access token and GET `/api/v1/records/{id}/` using the ID from the successful registration. The HQ token can read it. The seeded `lep_admin` also holds a Westeros officer assignment, but the HQ role takes precedence and stays read-only, so its registration attempts receive `403`.

## Review pending records

Records that start `pending` wait for an administrator of their country. `POST /api/v1/records/{id}/approve/` makes the record `active`, and `POST /api/v1/records/{id}/reject/` makes it `rejected`. Both decisions are final. The JSON body is optional and accepts one field, `note`: a reason of at most 500 characters, kept with the review's audit event and not returned in record responses. Any other field, such as a mistyped `notes`, returns `400` instead of being ignored. The record, its reviewer and its audit event are saved in one transaction.

The response is the updated record, the same as `GET /api/v1/records/{id}/`. `reviewed_by` holds the reviewer's `id` and `username`, and `reviewed_at` is the review time in UTC. Both are `null` until a record is reviewed.

| Situation | Response |
|---|---|
| The record is outside the caller's countries, or the ID is unknown | `404` `not_found` |
| The caller can see the record but does not administer its country. This includes LEP administrators and officers. | `403` `permission_denied` |
| The record is already `active` or `rejected` | `409` `conflict` |
| The body is not a JSON object or has a field other than `note`. This is checked first, because it says nothing about the record. | `400` `validation_error` |
| `note` is not text or is longer than 500 characters | `400` `validation_error` with `details.note` |

A pending record can still be reviewed after its country stops requiring approval. The audit event records whether approval was required at review time. Reviews count against the record write budget.

With the seeded demo, `essos_admin` rejects a pending Essos record:

```bash
curl -sS -X POST "$BASE/records/$RECORD/reject/" \
  -H "Authorization: Bearer $ACCESS" -H 'Content-Type: application/json' \
  --data '{"note": "Duplicate household registration."}'
```

```json
{
  "id": 196,
  "beneficiary_reference": "DEMO-ESS-076",
  "country": {"id": 2, "code": "ESS", "name": "Essos"},
  "district": {"id": 4, "name": "Central"},
  "program": {"id": 5, "name": "Livelihoods"},
  "status": "rejected",
  "registration_date": "2026-01-19",
  "has_verification_reference": false,
  "reviewed_by": {"id": 3, "username": "essos_admin"},
  "reviewed_at": "2026-12-07T12:05:23.955917Z",
  "created_at": "2026-12-07T12:04:43.518607Z"
}
```

Approving the same record afterwards returns `409`:

```json
{"error": {"code": "conflict", "message": "This action is not allowed in the target's current state."}}
```

## Dashboards

Each country response reads its headline figures, recent count and both breakdowns from the same database snapshot.

Dashboards count stored records on every request. Nothing is cached, so a registration appears in the next response. Each metric has one definition, used in the browser dashboards, the OpenAPI schema and [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md#dashboard-reporting).

| Metric | Definition |
|---|---|
| Registrations | All records that are not rejected. |
| Active beneficiaries | Records with status active. |
| Pending reviews | Records with status pending. |
| Rejected | Records with status rejected. |
| Registrations in the last 30 days | Registrations dated within the last 30 days in the country's time zone, including today. |

`GET /api/v1/dashboard/` returns `totals` and a `countries` row for every active, configured country, ordered by name. Countries without records appear with zeros, and `totals` is the sum of the rows. `GET /api/v1/countries/{id}/dashboard/` adds the caller's `my_role` in that country, the `rejected` count, the `recent_registrations` window with its first and last local dates, and a `by_program` and `by_district` row for every program and district in the country. Both responses include `generated_at` in UTC. Dashboards are not paginated and accept no query parameters. Any query parameter returns `400`.

The seeded demo returns these figures for `lep_admin`:

```json
{
  "totals": {"registrations": 300, "active_beneficiaries": 290, "pending_reviews": 10},
  "countries": [
    {"id": 2, "code": "ESS", "name": "Essos", "registrations": 85, "active_beneficiaries": 75, "pending_reviews": 10},
    {"id": 3, "code": "ULT", "name": "Ulthos", "registrations": 95, "active_beneficiaries": 95, "pending_reviews": 0},
    {"id": 1, "code": "WES", "name": "Westeros", "registrations": 120, "active_beneficiaries": 120, "pending_reviews": 0}
  ],
  "generated_at": "2026-12-07T10:17:42.311855Z"
}
```

`essos_officer` reads the Essos dashboard:

```json
{
  "country": {"id": 2, "code": "ESS", "name": "Essos", "timezone": "UTC"},
  "my_role": "country_officer",
  "totals": {"registrations": 85, "active_beneficiaries": 75, "pending_reviews": 10, "rejected": 0},
  "recent_registrations": {"days": 30, "start": "2026-11-08", "end": "2026-12-07", "count": 7},
  "by_program": [
    {"id": 6, "name": "Education", "registrations": 27, "active_beneficiaries": 24, "pending_reviews": 3},
    {"id": 4, "name": "Food Assistance", "registrations": 30, "active_beneficiaries": 27, "pending_reviews": 3},
    {"id": 5, "name": "Livelihoods", "registrations": 28, "active_beneficiaries": 24, "pending_reviews": 4}
  ],
  "by_district": [
    {"id": 4, "name": "Central", "registrations": 29, "active_beneficiaries": 25, "pending_reviews": 4},
    {"id": 5, "name": "North", "registrations": 28, "active_beneficiaries": 25, "pending_reviews": 3},
    {"id": 6, "name": "South", "registrations": 28, "active_beneficiaries": 25, "pending_reviews": 3}
  ],
  "generated_at": "2026-12-07T10:17:42.477941Z"
}
```

The same officer token receives `403` from `GET /api/v1/dashboard/` and `404` from the Westeros dashboard. The `404` matches the response for an unknown country ID.

```json
{"error": {"code": "permission_denied", "message": "You do not have permission to perform this action."}}
{"error": {"code": "not_found", "message": "Not found."}}
```

### Follow a registration from a country to HQ

1. Obtain an access token as `essos_officer` and register an Essos beneficiary with `POST /api/v1/records/`, using a district and an active program from the Essos dashboard. Essos requires approval, so the record is `pending`.
2. Obtain a separate token as `lep_admin` and read `GET /api/v1/dashboard/`. The totals change from 300/290/10 to 301/290/11 (registrations, active beneficiaries, pending reviews). Essos changes from 85/75/10 to 86/75/11. Westeros stays at 120/120/0 and Ulthos at 95/95/0.
3. Read the Essos dashboard again. `recent_registrations.count` is one higher.
4. Approve the record as `essos_admin`, through `POST /api/v1/records/{id}/approve/` or the Django admin. HQ now reads 301/291/10, and Essos 86/76/10. Westeros and Ulthos are unchanged.

## User directory

`GET /api/v1/users/` lists the people a caller may manage or oversee. Accounts are selected only through country memberships, never through staff or superuser status.

- **LEP administrators** see everyone with a membership in an active, configured country, with each of those memberships.
- **Country administrators** see everyone with a membership in a country they administer, and only those memberships. Someone who is also an officer in another country appears with the administered country's membership alone, so their role elsewhere stays private. A `mixed_role` account that administers Essos and serves as an officer in Westeros sees the Essos directory only.
- **Country officers** and accounts without an active administrator membership receive `403`.

Each result has `id`, `username`, `display_name` (the full name, or the username when no name is set), the account's `is_active`, and `memberships`. Each membership has its `id`, `country`, `role` and its own `is_active`. Responses never include email addresses, passwords, staff or superuser flags, groups or permissions. `count` is the number of people, not memberships. Results are ordered by username.

| Query parameter | Effect |
|---|---|
| `country` | People with a membership in this country ID. A country outside the caller's directory yields an empty list. |
| `role` | `country_admin` or `country_officer`. |
| `membership_active` | `true` or `false`: whether the matching membership is active or suspended. |
| `is_active` | `true` or `false`: whether the account itself is active. This is separate from `membership_active`. |
| `search` | Case-insensitive username prefix. |

`country`, `role` and `membership_active` must all match the same membership. For example, `?country=2&role=country_officer` returns Essos officers. It does not return `mixed_role`, who is an Essos administrator and a Westeros officer.

With the seeded demo, `essos_admin` reads its directory:

```bash
curl -sS "$BASE/users/" -H "Authorization: Bearer $ACCESS"
```

```json
{
  "count": 4,
  "next": null,
  "previous": null,
  "results": [
    {"id": 3, "username": "essos_admin", "display_name": "essos_admin", "is_active": true,
     "memberships": [{"id": 4, "country": {"id": 2, "code": "ESS", "name": "Essos"}, "role": "country_admin", "is_active": true}]},
    {"id": 4, "username": "essos_officer", "display_name": "essos_officer", "is_active": true,
     "memberships": [{"id": 5, "country": {"id": 2, "code": "ESS", "name": "Essos"}, "role": "country_officer", "is_active": true}]},
    {"id": 6, "username": "mixed_role", "display_name": "mixed_role", "is_active": true,
     "memberships": [{"id": 10, "country": {"id": 2, "code": "ESS", "name": "Essos"}, "role": "country_admin", "is_active": true}]},
    {"id": 7, "username": "regional_officer", "display_name": "regional_officer", "is_active": true,
     "memberships": [{"id": 9, "country": {"id": 2, "code": "ESS", "name": "Essos"}, "role": "country_officer", "is_active": true}]}
  ]
}
```

`?role=country_officer` narrows this to `essos_officer` and `regional_officer`. The same request from `lep_admin` returns all 10 seeded accounts; `regional_officer` and `mixed_role` then show both their Essos and Westeros memberships. The platform operator has no membership and is not listed. An `essos_officer` token receives `403`:

```json
{"error": {"code": "permission_denied", "message": "You do not have permission to perform this action."}}
```

## Suspend and reactivate officers

A country administrator can suspend another person's officer membership in a country they administer, and reactivate it later. Use the membership `id` from `GET /api/v1/users/`. Neither request takes a body.

- `POST /api/v1/memberships/{id}/suspend/` makes the membership inactive. The officer loses that country on their next request, including with an existing token or browser session. Their other memberships, account and any LEP administrator access are unchanged.
- `POST /api/v1/memberships/{id}/reactivate/` makes it active again.

Each change is saved with an audit event and a membership history entry in one transaction. The response is the membership as the directory shows it.

| Situation | Response |
|---|---|
| The caller cannot read the directory (officers and accounts without an assignment) | `403` `permission_denied` |
| The membership is outside the caller's directory, or the ID is unknown | `404` `not_found` |
| The membership is an administrator's, or the caller's own, or the caller is an LEP administrator | `403` `permission_denied` |
| The membership is already in the requested state | `409` `conflict` |

With the seeded demo, `essos_admin` suspends `regional_officer` in Essos:

```bash
curl -sS -X POST "$BASE/memberships/$MEMBERSHIP/suspend/" -H "Authorization: Bearer $ACCESS"
```

```json
{"id": 9, "country": {"id": 2, "code": "ESS", "name": "Essos"}, "role": "country_officer", "is_active": false}
```

`regional_officer` then receives `404` for the Essos country and still reads Westeros. Reactivating restores Essos. The same token gets `403` when it tries to suspend `mixed_role`, who administers Essos.

## Errors and request limits

Every error uses the envelope `{"error": {"code", "message", "details"}}`. `details` appears only on validation errors. Each code has one fixed message.

| Status | `error.code` | Meaning |
|---|---|---|
| `400` | `validation_error` | Invalid input. `details` maps field names to message lists. Duplicate beneficiary references return a field error. |
| `400` | `bad_request` | The body is not valid JSON. |
| `401` | `not_authenticated` | No credentials were sent. Includes `WWW-Authenticate`. |
| `401` | `token_not_valid` | The bearer or refresh token is malformed or expired, or the refresh token was already used or revoked. Includes `WWW-Authenticate`. |
| `401` | `authentication_failed` | Bad sign-in credentials, or an access or refresh token for an account that can no longer sign in. Inactive, removed and unknown accounts receive the same response. |
| `403` | `csrf_failed` | A session-authenticated write did not send the `csrftoken` cookie value as `X-CSRFToken`. |
| `403` | `permission_denied` | The country cannot be written with the caller's role, a caller without the LEP administrator role requested `/api/v1/dashboard/`, a caller who is neither an LEP administrator nor an active country administrator requested `/api/v1/users/`, or a review or membership change was attempted without administering the target's country. Unknown and unavailable target countries receive the same response. |
| `404` | `not_found` | A requested country, country dashboard, record or membership is missing or outside the caller's scope, a requested page is unavailable, or, with debug off, no API route matches the path. |
| `405` | `method_not_allowed` | The route does not support the requested method. |
| `409` | `conflict` | The target's state does not allow the action: the record was already reviewed, or the membership is already suspended or active. |
| `415` | `unsupported_media_type` | The request body is not `application/json`. |
| `429` | `throttled` | The applicable rate limit was reached. Includes `Retry-After` in seconds. |
| `500` | `server_error` | The server failed unexpectedly. The response says nothing more; the server log records the exception type, route pattern, view and user ID, without the exception message, query string, headers or body. |

`ve_platform/tests/test_api_errors.py` makes a real request for each of these errors and checks the envelope and headers.

### Request limits

| Budget | Limit | Applies to | Counted per |
|---|---|---|---|
| Anonymous | 30 per minute | Every request without credentials | Client IP |
| User | 120 per minute | Every authenticated request | Account |
| Sign-in | 5 per minute | Token obtain, refresh and sign-out together | Client IP |
| Record writes | 30 per minute | Record registration, approval and rejection together | Account |
| Dashboards | 60 per minute | Both dashboard routes together | Account |

A route budget is added to the anonymous and user budgets, never in place of them, so a dashboard read also counts toward the user's 120. The first exhausted budget answers `429` with `Retry-After`.

- **Shared counters.** With `REDIS_URL` set, every application process counts in one Redis, so a client cannot multiply its budget by reaching different processes. Without it, each process keeps its own in-memory counters, which only suits a single development server. If Redis is unreachable, throttled requests fail with `500`. The Redis client has two-second socket connect and read timeouts. End-to-end response time can vary.
- **Client identity.** With `TRUSTED_PROXY_COUNT=0` (the default), IP budgets use the address of the connecting peer and ignore `X-Forwarded-For`, which any client can set. Behind proxies you control, set the count to the number of proxies that append to `X-Forwarded-For`. The API then uses the address that many hops from the end of the header.
- **Order of checks.** On protected routes, authentication and the route's permission run before the budgets. Missing or invalid credentials (`401`) and route-level refusals (`403`), such as an officer requesting the HQ dashboard, the user directory or a membership change, are never counted and never return `429`. Refusals decided by the operation itself come after the budgets and do count: a review in a country the caller does not administer (`403`), a registration in an unavailable country (`403`), or a target outside the caller's scope (`404`). The token routes need no prior credentials, so every attempt there, including a wrong password, counts toward the sign-in budget.
- **Small overshoot.** Each budget is read and then updated as two cache operations, so simultaneous requests can let a few more through than the limit. The budgets slow abuse; they are not exact quotas.
- **Browser sign-in.** The Django login and admin login forms are not API routes and are not covered by these budgets. Protect them, and the whole site, with coarse per-IP limits at the load balancer or CDN, which also absorb floods the application should never see.

Swagger UI and the schema endpoint are available in debug mode when `API_DOCS_ENABLED=True`. Swagger assets are served locally and bearer authorization is cleared on reload. CI validates the generated OpenAPI schema.
