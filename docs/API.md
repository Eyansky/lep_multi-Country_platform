# LEP API reference

Use `/api/v1/` with JSON requests and responses. Paths end in a slash. IDs are integers, dates use `YYYY-MM-DD`, and record creation timestamps use UTC. Every API response, including tokens and errors, is sent with never-cache headers (`Cache-Control: max-age=0, no-cache, no-store, must-revalidate, private`), so browsers and shared caches do not keep beneficiary data or credentials.

## Authentication and roles

`POST /api/v1/auth/token/` accepts a Django username and password. It returns an `access` token valid for 10 minutes and a `refresh` token valid for one day. This release has no refresh endpoint, so the `refresh` token cannot be redeemed yet. When an access token expires, the API returns `401` with `token_not_valid`. Request a new pair from `/api/v1/auth/token/`. The authentication lifecycle release adds `POST /api/v1/auth/token/refresh/` with refresh-token rotation, a token blacklist and logout. These share the 5 requests per minute sign-in budget. Send `Authorization: Bearer <access>` for protected requests. A signed-in Django browser session also works. Send the current `csrftoken` cookie value as `X-CSRFToken` on session-authenticated writes.

Country officers and country administrators can read and register records in their active, configured assignments. LEP administrators can read across active, configured countries. The `lep_admin` role takes precedence over local roles. A signed-in account without a business assignment sees empty lists. Role and country activity are evaluated on each request.

## Endpoints

| Method and path | Response |
|---|---|
| `POST /api/v1/auth/token/` | `200` with `access` and `refresh`. Inactive accounts and bad credentials receive the same `401`. |
| `GET /api/v1/countries/` | `200` with a paginated list of `id`, `code`, `name` and `my_role`. Role values are `lep_admin`, `country_admin` and `country_officer`. |
| `GET /api/v1/countries/{id}/` | `200` with the list fields plus `is_active`, `timezone`, `currency`, and `config` containing `workflow`, `requires_approval` and `requires_verification_reference`. |
| `GET /api/v1/records/` | `200` with paginated records in scope. |
| `POST /api/v1/records/` | `201` with the newly registered record. The record and its audit event commit together. |
| `GET /api/v1/records/{id}/` | `200` with a single visible record. |

Both lists return `count`, `next`, `previous`, and `results`. `count` covers the full authorized result set after filtering. `page` starts at 1 and invalid or unavailable pages return `404`. `page_size` defaults to 25, caps at 100, and falls back to 25 for invalid values. Country list results are ordered by name. Each list accepts only its documented query parameters. An unknown or misspelled parameter, such as `statuss`, returns `400` with a `details` entry for that parameter instead of an unfiltered list.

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
  "created_at": "2026-12-07T10:00:00.123456Z"
}
```

Repeat the POST with a different country's ID and the same officer token. The response is `403`, and the attempt leaves the record and audit counts unchanged.

```json
{"error": {"code": "permission_denied", "message": "You do not have permission to perform this action."}}
```

Use `lep_admin` to obtain a separate access token and GET `/api/v1/records/{id}/` using the ID from the successful registration. The HQ token can read it. The seeded `lep_admin` also holds a Westeros officer assignment, but the HQ role takes precedence and stays read-only, so its registration attempts receive `403`.

## Errors and request limits

Every error uses the envelope `{"error": {"code", "message", "details"}}`. `details` appears only on validation errors. Each code has one fixed message.

| Status | `error.code` | Meaning |
|---|---|---|
| `400` | `validation_error` | Invalid input. `details` maps field names to message lists. Duplicate beneficiary references return a field error. |
| `400` | `bad_request` | The body is not valid JSON. |
| `401` | `not_authenticated` | No credentials were sent. Includes `WWW-Authenticate`. |
| `401` | `token_not_valid` | The bearer token is malformed or expired. Obtain a new token. Includes `WWW-Authenticate`. |
| `401` | `authentication_failed` | Bad sign-in credentials, or a token for an account that can no longer sign in. Inactive and unknown accounts receive the same response. |
| `403` | `csrf_failed` | A session-authenticated write did not send the `csrftoken` cookie value as `X-CSRFToken`. |
| `403` | `permission_denied` | The country cannot be written with the caller's role. Unknown and unavailable target countries receive the same response. |
| `404` | `not_found` | A requested country or record is missing or outside the caller's scope, or a requested page is unavailable. |
| `405` | `method_not_allowed` | The route does not support the requested method. |
| `415` | `unsupported_media_type` | The request body is not `application/json`. |
| `429` | `throttled` | The applicable rate limit was reached. Includes `Retry-After` in seconds. |

The local API uses Django's in-process cache for counters. The anonymous budget is 30 requests per minute per peer IP and token obtain has an additional 5 per minute per peer IP. Authenticated requests have a 120 per minute user budget, and record creation has an additional 30 per minute user budget. Authentication and permission failures can occur before a throttle runs. The app uses the immediate peer address for IP counters. A shared cache and trusted proxy configuration are deployment work.

Swagger UI and the schema endpoint are available in debug mode when `API_DOCS_ENABLED=True`. Swagger assets are served locally and bearer authorization is cleared on reload. CI validates the generated OpenAPI schema.
