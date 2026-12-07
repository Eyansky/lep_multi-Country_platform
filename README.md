# LEP Multi-Country Platform

[![Develop CI](https://github.com/Eyansky/lep_multi-Country_platform/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/Eyansky/lep_multi-Country_platform/actions/workflows/ci.yml?query=branch%3Adevelop)
[![Test coverage](docs/coverage.svg)](#tests-and-coverage)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](#1-requirements)
[![Django 5.2](https://img.shields.io/badge/Django-5.2-092E20?logo=django&logoColor=white)](requirements.txt)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](compose.yaml)

A Django prototype for Let's End Poverty (LEP). Headquarters sees live beneficiary figures across Westeros, Essos and Ulthos, while country teams register and review beneficiaries under their own rules. Django admin, the dashboards and the REST API share one country-access policy. PostgreSQL stores tenant-owned records in a shared schema and Redis shares API request-limit counters across processes.

[Quick start](#2-run-locally) · [Browser walkthrough](#review-in-the-browser) · [Swagger](#review-in-swagger) · [Tests](#tests-and-coverage) · [Architecture and docs](#7-documentation) · [Known limits](#11-limitations-and-deferred-work)

## 1. Requirements

- Python 3.12 with `venv` and `pip`
- Docker with the Compose plugin for PostgreSQL 16 and Redis 7
- A browser for the dashboard and Swagger UI. The command-line demo also uses a POSIX shell and `curl`.

Runtime versions are pinned in `requirements.txt`, including Django 5.2.20, Django REST Framework 3.17.2, Simple JWT, drf-spectacular, its Swagger UI assets, psycopg, the Redis client and Gunicorn. Test tooling is pinned in `requirements-dev.txt`.

## 2. Run locally

Run these commands from the repository root. If you are reviewing the release before it is merged, check out the pull request's source branch, `develop`.

> [!IMPORTANT]
> Start with a fresh database. This implementation introduces the custom `accounts.User` model in its initial migrations. A database initialized with the starter's default user model cannot be upgraded in place with `migrate`. Keep any starter data and rehearse its export and import into a fresh database before replacing that installation.

### macOS and Linux

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
[ -f .env ] || cp .env.example .env
docker compose up -d --wait db redis
python manage.py migrate --noinput
python manage.py createsuperuser --username demo_operator --email operator@example.test
python manage.py seed_demo --operator demo_operator
python manage.py runserver 127.0.0.1:8000
```

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --wait db redis
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py createsuperuser --username demo_operator --email operator@example.test
.\.venv\Scripts\python.exe manage.py seed_demo --operator demo_operator
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Choose a password for `demo_operator` when prompted. `seed_demo` prints the generated password when it creates the demo accounts. To choose a shared demo password, set `DEMO_PASSWORD` in `.env` before the first seed. If you already have a local superuser in this project, use that username for `--operator`.

| Open | Use it to |
|---|---|
| [Dashboard](http://127.0.0.1:8000/) | Sign in as `lep_admin` for HQ totals or as a country user for assigned countries and actions. |
| [Django admin](http://127.0.0.1:8000/admin/) | Provision countries and accounts as `demo_operator`, or use a country role for registration, review and officer management. |
| [Swagger UI](http://127.0.0.1:8000/api/v1/docs/) · [OpenAPI schema](http://127.0.0.1:8000/api/v1/schema/) | Authenticate with a demo account and execute requests from the API contract. |
| [Health](http://127.0.0.1:8000/health/) | Verify that Django is responding. |

### Review in the browser

1. Sign in as `lep_admin`. Confirm the three country rows and the HQ totals of **300 registrations, 290 active beneficiaries and 10 pending reviews** on a fresh seed.
2. In another browser profile, sign in as `westeros_officer`. Confirm that the dashboard lists Westeros. Open **Westeros → Register a beneficiary** and use a unique reference to create an **Active** record.
3. As `essos_officer`, register a beneficiary in Essos. The record starts **Pending**. Switch to `essos_admin`, open **Essos → Review pending records**, select the record and choose **Approve selected pending records**. Reload the HQ dashboard to see the change.
4. As `ulthos_officer`, open the registration form. Try submitting without a verification reference, then supply one to complete the registration.

For the complete seeded account list, live role changes, and expected API responses, see [Demo accounts](#seed-the-operational-demo), [Role changes](#walk-through-role-changes-with-one-session), and the [command-line demonstration](#8-five-minute-demonstration).

### Review in Swagger

1. Open [Swagger UI](http://127.0.0.1:8000/api/v1/docs/). Under **auth**, run **Obtain a token pair** (`POST /api/v1/auth/token/`) with the `lep_admin` credentials.
2. Copy the response's `access` value into the **jwtAuth** field in the **Authorize** dialog. Execute `GET /api/v1/dashboard/` and compare it with the browser dashboard. Execute `GET /api/v1/countries/` to get country IDs.
3. Obtain a token for `westeros_officer` and replace the authorization. The country list shows Westeros, the HQ dashboard returns `403`, and requesting the known Essos ID returns `404`.

Refresh tokens, write examples and request limits are documented in the [API reference](docs/API.md).

### Troubleshooting

- **Database or Redis connection errors.** Run `docker compose ps` and `docker compose logs db redis`. The default host ports are `55432` and `56379`. If you change them, update the URLs in `.env` and the Compose port mappings together.
- **No countries or demo users.** Run `seed_demo` after `migrate`. Keep `DJANGO_DEBUG=True` for the local demo. Seeding again preserves existing passwords and record reviews.
- **Swagger returns 404.** Check that `DJANGO_DEBUG=True` and `API_DOCS_ENABLED=True` in the environment that started Django.
- **Swagger returns 429.** Wait for the response's `Retry-After` interval. Token issue, refresh and revocation share one budget of five requests per minute per client IP.
- **Quick look with SQLite.** Clear `DATABASE_URL` and `REDIS_URL` from both your shell and `.env`, skip the Compose step, and run the remaining commands against a fresh `db.sqlite3`. Use PostgreSQL and Redis to verify database constraints, concurrent writes and shared request limits.

Stop the Django server with Ctrl+C. Run `docker compose stop db redis` to stop the backing services and keep the local data.

### Environment variables

Settings read their values from the process environment through small functions in `ve_platform/env.py`.

- **Host process:** at start-up Django loads `.env` from the project root. A variable that is already set in the environment (your shell, CI or a container) takes precedence over the file.
- **Containers:** Docker Compose reads the same `.env` file and passes `POSTGRES_PASSWORD` to the PostgreSQL container. The Redis container needs no settings and persists nothing.
- **CI:** the workflow sets the values directly. It doesn't use a `.env` file.

`.env` is git-ignored. Never commit real secrets.

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | local SQLite file | Database URL, e.g. `postgresql://lep:lep_local@127.0.0.1:55432/lep`. URL-encode special characters in the password. |
| `DJANGO_SECRET_KEY` | development-only key in debug mode | Signing key for sessions and API tokens. Required when `DJANGO_DEBUG=False`: start-up rejects a missing key and both published development values. Set a unique, secret value for any shared environment. |
| `DJANGO_DEBUG` | `True` | `true/false`, `1/0`, `yes/no` or `on/off`. Any other value stops start-up with an error. |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma-separated host names. Blank entries are ignored. |
| `API_DOCS_ENABLED` | `True` | Enables Swagger UI and the OpenAPI endpoint when `DJANGO_DEBUG=True`. Both routes return `404` with debug off. |
| `CSRF_TRUSTED_ORIGINS` | none | Comma-separated origins, such as `https://lep.example.org`, allowed to send browser form and session API writes. Needed when the site is served over HTTPS behind a proxy. |
| `REDIS_URL` | unset (process memory) | Redis for request-limit counters, e.g. `redis://127.0.0.1:56379/0`. Set it whenever more than one process serves the app, so they share one budget. |
| `TRUSTED_PROXY_COUNT` | `0` | Number of controlled proxies in front of Django that append `X-Forwarded-For` and set `X-Forwarded-Proto`. At `0` both headers are ignored. |
| `JWT_ACCESS_MINUTES` | `10` | Access token lifetime in minutes, a whole number of at least 1. |
| `JWT_REFRESH_DAYS` | `1` | Refresh token lifetime in days, a whole number of at least 1. |
| `DJANGO_SECURE_SSL_REDIRECT` | `True` when debug is off | Redirects HTTP to HTTPS, except `/health/`. Turn off only where TLS is not yet in front of the app. |
| `DJANGO_SECURE_HSTS_SECONDS` | `31536000` when debug is off, else `0` | HSTS lifetime, including subdomains. Start lower during a first rollout; `0` disables it. |
| `DEMO_PASSWORD` | generated for new demo users | Optional shared password for accounts created by the local demo commands. Existing passwords are preserved. |
| `POSTGRES_PASSWORD` | none (required by Compose) | Password for the Compose PostgreSQL container. It must match the password in `DATABASE_URL`. |

### Production settings

Set `DJANGO_DEBUG=False` for any shared environment. Django then requires `DJANGO_SECRET_KEY`, redirects HTTP to HTTPS, sends HSTS, and marks session and CSRF cookies secure and, for sessions, HTTP-only. These cookie flags cannot be turned off outside debug mode. Set `DJANGO_ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` to the public host. Export the deployment key from your secret manager before checking the configuration:

```bash
DJANGO_DEBUG=False DJANGO_ALLOWED_HOSTS=lep.example.org \
  python manage.py check --deploy --fail-level WARNING
```

Serve a shared environment with Gunicorn, not `runserver`. Apply migrations once per release, before new processes take traffic, and collect static files for the proxy to serve from `staticfiles/` at `/static/`:

```bash
python manage.py migrate --noinput
python manage.py collectstatic --noinput
gunicorn ve_platform.wsgi --bind 127.0.0.1:8000 --workers 3
```

CI runs the same sequence with production values and checks the health probe and the HTTPS redirect.

- **Proxy.** Terminate TLS at a proxy you control and set `TRUSTED_PROXY_COUNT` to the number of proxies in front of Django. The proxy must overwrite, not pass on, a client's own `X-Forwarded-Proto`. Rate limits then key on the real client address.
- **Request limits.** Set `REDIS_URL` so every process shares one set of counters. Add coarse per-IP limits at the load balancer or CDN; they also cover the browser login forms, which the API budgets do not.
- **Request size.** The application advertises no body-size limit. Django's upload limit does not cover the API's streamed JSON parsing, so set the limit at the proxy (for example `client_max_body_size` in nginx).
- **API documentation.** Swagger UI and the schema return `404` whenever debug is off. They are served only in local development with `API_DOCS_ENABLED=True`, and Swagger forgets the bearer token on reload.
- **Health check.** `/health/` stays reachable over plain HTTP and reports process liveness. Track PostgreSQL and Redis readiness separately when deploying.
- **Logs.** Unexpected API errors are logged to the process output with the exception type, route pattern, view and user ID. Credentials, request bodies, query strings and exception messages are left out.
- **HSTS preload.** HSTS preloading is not enabled, and the related deployment warning is silenced. Opting in commits the domain to browser preload lists.

### Tests and coverage

Run the same test script as CI in a POSIX shell with the virtual environment active. On Windows, use Git Bash and activate the environment with `source .venv/Scripts/activate`. Use an unused Redis database for the shared-counter test.

```bash
TEST_REDIS_URL=redis://127.0.0.1:56379/15 scripts/test
```

It runs the pytest suite under coverage.py with branch measurement and prints any missing lines and branches. It fails if total statement and branch coverage of first-party Python drops below **100%**, or if the committed badge (`docs/coverage.svg`) no longer matches the measured total. After a change in coverage, regenerate the badge with `python scripts/badge.py` and commit it. The test header shows which database backend the suite used. With `DATABASE_URL` set, that's PostgreSQL.

Coverage discovers files from disk (`source = ["."]`), so a module that no test imports still counts as 0%. The only exclusions are configured in `pyproject.toml`:

- test modules, `conftest.py` and `ve_platform/test_settings.py`. These are the measuring code.
- `.venv/` and `.local/`. These hold third-party packages and private local files.

Migrations are measured. Generated migrations run in full when the test database is built, and any handwritten migration logic must be tested.

CI (`.github/workflows/ci.yml`) runs on every push and on every pull request into `develop` or `main`. It runs Ruff, the Django system check, the deployment check with production values, migrations against a fresh PostgreSQL 16 database (twice, to show they can be rerun), migration-drift detection, OpenAPI schema validation, the setup rehearsal (`scripts/rehearse`) and `scripts/test`. A Redis 7 service lets the shared rate-limit test run; locally that test runs only when `TEST_REDIS_URL` is set, for example `TEST_REDIS_URL=redis://127.0.0.1:56379/15 scripts/test`. The rest of the suite uses an isolated in-memory cache.

`scripts/rehearse` replays the documented setup end to end. It migrates a fresh database, creates an operator, seeds the demo, starts the server, signs in through the browser form and the API, and checks that both dashboards show 300 registrations, 290 active beneficiaries and 10 pending reviews. It then changes a password, approves a pending record, and checks that both survive a second seed. Finally it sends six token requests in succession and checks that the sixth returns `429` with a positive `Retry-After`. CI runs the rehearsal on every push with a separate PostgreSQL database and an empty Redis database.

After the local setup above, create a disposable PostgreSQL database and use a dedicated, empty Redis database. Use your Compose password in `DATABASE_URL` if you changed the default.

```bash
docker compose exec -T db createdb --username=lep lep_rehearsal
DATABASE_URL=postgresql://lep:lep_local@127.0.0.1:55432/lep_rehearsal \
REDIS_URL=redis://127.0.0.1:56379/14 DEMO_PASSWORD='<any password>' scripts/rehearse
```

The script checks both targets before it migrates. For another run, create a fresh PostgreSQL database and point `DATABASE_URL` at it. Redis request counters expire automatically. Use an unused Redis database if the previous run's counters are still present.

The SQLite fallback is only for a quick look. Locking, concurrency and database constraint evidence comes from PostgreSQL.

Coverage baseline: the unmodified starter (`bf66fa2`) measured 82% statement and branch coverage, excluding tests. The dashboard view, `asgi.py` and `wsgi.py` were never executed.

## 3. Country access and provisioning

Countries share a PostgreSQL schema. Each country assignment links one user to one country and gives that user a role there. An assignment is effective when the user, assignment and country are active and the country has a recognized workflow configuration.

| Role | Django admin access |
|---|---|
| LEP administrator | Reads all active, configured countries and their memberships. HQ access takes precedence over local roles. |
| Country administrator | Reads assigned countries and membership rows in countries they administer. Approves or rejects pending records, and suspends or reactivates officer memberships, in those countries. |
| Country officer | Reads assigned countries. |
| Delegated platform operator | Provisions countries and ordinary accounts, changes ordinary account passwords, and edits country assignments. Can add or remove the read-only LEP Administrators group. Grant trusted staff the explicit `accounts.provision_platform` permission. |
| Superuser | Has full provisioning access, including privileged accounts, the group editor, and direct grants. Use a local superuser for the walkthrough. |

Django uses staff status to admit users to the admin site. The country policy determines which data they can see. A delegated operator can manage an account with no direct permissions, with either the dedicated HQ group or no group assignments. The HQ group is available to delegated operators when it grants only the country read permission. For a country outside your scope, the admin uses its standard object-not-found redirect. An operator can create a country and set its workflow and flags on the same form. The country is saved inactive until its configuration is saved, in the same transaction. Each country assignment change records the operator, the previous role and activity, and the resulting values.

### Suspend and reactivate officers

A country administrator can suspend an officer's assignment in a country they administer, for example when the officer is on leave, and reactivate it later. Open **Admin → Country memberships**, select the officer rows, and choose **Suspend selected officer memberships** or **Reactivate selected officer memberships**. The API offers the same operation (see the [API reference](docs/API.md#suspend-and-reactivate-officers)). Only that one assignment changes. The officer's other countries, account and password stay as they are, and the change applies on their next request. Administrator assignments, the administrator's own assignment, and rows outside their countries are skipped and reported. Each change is audited, appears in the assignment history, and is listed on the membership's admin **History** page. LEP administrators can read the list but cannot suspend anyone.

### Walk through role changes with one session

After migrations, create a local superuser if you need one. Run the following with `DJANGO_DEBUG` enabled, substituting the superuser's username.

```bash
python manage.py seed_access_demo --operator <operator-username>
```

The command prepares Westeros, Essos and Ulthos and starts `demo_user` as a Westeros country officer. Use `DEMO_PASSWORD` or the generated password printed on first setup. Rerunning the command restores Westeros-only officer access and preserves the password. An existing account created outside the current demo commands requires explicit adoption. To adopt a confirmed legacy demo account, add `--adopt-demo-user demo_user` once. Direct permissions and unexpected group memberships block adoption.

Open **Admin → Users → demo_user** as the operator. In a separate browser profile, sign in to Django admin once as `demo_user`. Keep that session open. Save each change on the user form, then refresh **Assigned countries** and the site's dashboard (`/`) in the second profile.

| Step | Operator change | What the open `demo_user` session shows |
|---|---|---|
| Westeros officer | Use the starting assignment. | Westeros only, with the country officer role. |
| Essos administrator | Clear **Active** for Westeros. Add an active Essos assignment with **Country administrator**. | Essos only. **Country memberships** is available for Essos. |
| Mixed-country roles | Reactivate the Westeros officer assignment. Leave the Essos administrator assignment active. | Westeros as officer and Essos as administrator. **Country memberships** stays scoped to Essos. |
| HQ reader | Add **LEP Administrators** in **Groups**. Leave both country assignments active. | Westeros, Essos and Ulthos as read-only HQ. **Country memberships** covers all three countries. |
| No assignments | Remove **LEP Administrators** and clear **Active** for both assignments. | **Assigned countries** is empty. The dashboard says “No country assigned.” |

## 4. Beneficiary registration

Platform operators can add districts and programs in Django admin after a country has been created. District and program names are unique within the country. The operator can rename either and can deactivate a program to prevent new registrations against it.

Country administrators and officers can open **Admin → Beneficiary records → Add beneficiary record** for their assigned countries. Staff with multiple writable countries choose one before seeing its districts and active programs. Use a beneficiary reference of 3–40 letters, digits or hyphens and a registration date through today in the selected country's timezone. HQ can read the records of all active, configured countries.

| Country | Result of a valid registration |
|---|---|
| Westeros | Active |
| Essos | Pending |
| Ulthos | Active after a verification reference is supplied |

The registration service takes the actor from the signed-in request, derives the initial status from the country configuration, and saves one audit event with the record in the same transaction. Verification references are accepted on creation. Record detail shows whether one was provided, and audit metadata contains the initial status. Verification references may repeat because the assessment does not define a person-level uniqueness rule. Beneficiary references are unique per country.

PostgreSQL checks that a record's district and program belong to its country and prevents country reassignment for all three. The registration service checks those relationships on PostgreSQL and SQLite and handles writes from Django admin and the API. [Records schema and integrity decisions](docs/records.md)

### Review pending registrations

Administrators of a country that requires approval review its pending records. As `essos_admin`, open **Admin → Beneficiary records** and filter by **Pending**, or follow **Review pending records** on the Essos dashboard. Either select records and choose **Approve selected pending records** or **Reject selected pending records**, or open one record and use **Review this registration**. Bulk rejection first shows a confirmation page that lists the pending records it will reject and takes an optional note. The record page's panel takes the same note, of up to 500 characters. Approval makes a record active. Rejection is final, and rejected records no longer count as registrations. The record page shows the reviewer, the review time and the **Review note**, each review is audited with its note, and the record's **History** lists who approved or rejected it. Records that are not pending, or in a country you only view, are skipped and reported. Officers and LEP administrators never see these actions.

### Seed the operational demo

Apply migrations, create a local platform operator, and run with `DJANGO_DEBUG` enabled:

```bash
python manage.py seed_demo --operator <operator-username>
```

The command creates three districts and three programs per country. A fresh demo has 120 active registrations in Westeros, 75 active and 10 pending in Essos, and 95 verified active in Ulthos. The 300 synthetic registrations are marked as historical imports. New registrations through admin are audited.

| Accounts | Access |
|---|---|
| `lep_admin` | Read-only HQ, with a Westeros officer assignment to demonstrate HQ precedence |
| `westeros_admin`, `essos_admin`, `ulthos_admin` | Administrator in the named country |
| `westeros_officer`, `essos_officer`, `ulthos_officer` | Officer in the named country |
| `regional_officer` | Officer in Westeros and Essos |
| `mixed_role` | Officer in Westeros and administrator in Essos |
| `demo_user` | Westeros officer at the start of the assignment walkthrough |

Sign in with `DEMO_PASSWORD` or the password printed when the command creates accounts. Rerunning it restores missing fixtures and the `demo_user` starting assignment while preserving existing passwords, live records, and review history. Reruns also preserve any HQ access revocation for a recognized `lep_admin` account.

To reuse accounts from an earlier demo, verify that each account is dedicated to the demo and repeat `--adopt-demo-user <username>` for each existing account in one run. Both demo commands recognize an adoption after it commits. A name collision without adoption, a conflicting live record reference, or incompatible country configuration stops the seed without committing partial changes.

### Dashboards

Signing in opens the dashboard for your role. The Django admin header links back to it.

- **LEP administrators** see the LEP overview: total registrations, active beneficiaries and pending reviews, then one row per active country with the same three counts. Countries without records show zeros.
- **Country administrators and officers** see their assigned countries, their role in each and the same counts. An account without an active assignment sees “No country assigned” and is asked to contact the platform operator.
- **Each country dashboard** shows the viewer's role, the registration, active, pending and rejected counts, registrations in the last 30 days of the country's calendar, and program and district breakdowns. All counts in a country report are read in one database statement. Staff also get links to the Django admin pages they can open for that country.

After a fresh seed, the overview shows 300 registrations, 290 active beneficiaries and 10 pending reviews: Westeros 120/120/0, Essos 85/75/10 and Ulthos 95/95/0. A new Essos registration starts pending, so the totals become 301/290/11. When `essos_admin` approves it, they become 301/291/10, with Essos at 86/76/10. The dashboards count stored records on each request, and every page states how each number is counted. The [API reference](docs/API.md#dashboards) lists the metric definitions and the matching JSON endpoints.

## 5. Business context

Let's End Poverty (LEP) operates in Westeros, Essos and Ulthos. Headquarters needs a consolidated view, and each country team runs its own operations under its own rules.

The assessment's illustrative figures are reproduced by the seed from stored records. Nothing is hardcoded:

| Country | Illustrative beneficiaries | Seeded records | Registration rule |
|---|---:|---|---|
| Westeros | 120 | 120 active | Records start active. |
| Essos | 85 | 75 active and 10 pending | Records wait for a country administrator's approval. |
| Ulthos | 95 | 95 active, each with a verification reference | A verification reference is required. |

Essos shows 85 registrations next to 75 active beneficiaries, because a registration awaiting review is not yet an approved beneficiary ([decision](docs/TECHNICAL_DECISIONS.md#dashboard-reporting)). Each operational record holds the suggested fields: a beneficiary reference, country, district, program, status and registration date. It also holds an optional write-only verification reference and the reviewer.

## 6. Countries and records API

The JSON API at `/api/v1/` provides country and beneficiary record lists and detail, audited beneficiary registration and review, the HQ and country dashboards, a scoped user directory for LEP and country administrators, and officer suspension and reactivation for country administrators. Sign in with a bearer token from `/api/v1/auth/token/`, renew it at `/api/v1/auth/token/refresh/` and sign out at `/api/v1/auth/token/blacklist/`, or use the existing Django login and send a CSRF token with writes. See the role rules, filters, and a seeded registration walkthrough in the [API reference](docs/API.md).

Open `/api/v1/docs/` locally to try the API in Swagger UI. Download the OpenAPI schema from `/api/v1/schema/` or generate and validate it from the command line.

```bash
python manage.py spectacular --validate --fail-on-warn --file /tmp/lep-openapi.yaml
```

Requests are rate limited per client IP and per account, with stricter budgets for sign-in, record writes and dashboards. Counters live in Redis when `REDIS_URL` is set, so every process enforces the same budgets. See [Request limits](docs/API.md#request-limits).

## 7. Documentation

| Document | Contents |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Architecture diagrams, module boundaries, tenant isolation, country configuration, HQ aggregation, secure API communication and the deployment model. |
| [ERD.md](docs/ERD.md) | Entity relationship diagram, tables, constraints, indexes and migrations. |
| [API.md](docs/API.md) | Endpoints, authentication, role rules, filters, verified examples, errors and request limits. |
| [TECHNICAL_DECISIONS.md](docs/TECHNICAL_DECISIONS.md) | Decisions, alternatives and trade-offs, designs not built, and the answers to the four reflection questions. |
| [records.md](docs/records.md) | Records schema summary and integrity decisions. |

The reflection answers cover [deployment and maintenance](docs/TECHNICAL_DECISIONS.md#1-how-would-you-deploy-and-maintain-this-application-across-westeros-essos-and-ulthos), [a substantially different workflow](docs/TECHNICAL_DECISIONS.md#2-how-would-you-accommodate-a-country-introducing-a-substantially-different-operational-workflow), [the largest risks](docs/TECHNICAL_DECISIONS.md#3-what-are-the-biggest-architectural-or-technical-risks-in-your-implementation) and [another week of work](docs/TECHNICAL_DECISIONS.md#4-if-you-had-another-week-to-work-on-this-solution-what-would-you-improve-and-why).

| Directory | Responsibility |
|---|---|
| `accounts/` | Users, roles, country assignments and token lifecycle |
| `countries/` | Country configuration, workflow rules and tenant access policy |
| `records/` | Beneficiary registration, review and audit history |
| `reporting/` | Country reports and HQ aggregation |
| `core/` and `ve_platform/` | Browser and API infrastructure, project settings and routes |

## 8. Five-minute demonstration

Start from a fresh seed: run section 2's setup and [Seed the operational demo](#seed-the-operational-demo), then start the server. Look up IDs in the live database, as the commands below do, instead of assuming them. Run the commands from the project root with the virtual environment active.

```bash
BASE=http://127.0.0.1:8000/api/v1
PASSWORD='<demo password>'
token() {
  curl -sS "$BASE/auth/token/" -H 'Content-Type: application/json' \
    --data "{\"username\":\"$1\",\"password\":\"$PASSWORD\"}" |
    python -c 'import json, sys; print(json.load(sys.stdin)["access"])'
}
get() { curl -sS -w ' [%{http_code}]\n' -H "Authorization: Bearer $1" "$BASE/$2"; }
post() {
  curl -sS -w ' [%{http_code}]\n' -H "Authorization: Bearer $1" \
    -H 'Content-Type: application/json' --data "$3" "$BASE/$2"
}
# Prints a value from the JSON on standard input, e.g. pick "['totals']".
pick() { python -c "import json, sys; print(json.load(sys.stdin)$1)"; }
# Prints the ID of the country with code $1, as HQ sees it.
country() {
  curl -sS -H "Authorization: Bearer $HQ" "$BASE/countries/" |
    python -c "import json, sys; print(next(c['id'] for c in json.load(sys.stdin)['results'] if c['code'] == '$1'))"
}

# 1. HQ sees 300 registrations, 290 active beneficiaries and 10 pending reviews.
HQ=$(token lep_admin)
curl -sS -H "Authorization: Bearer $HQ" "$BASE/dashboard/" | pick "['totals']"
WES=$(country WES); ESS=$(country ESS); ULT=$(country ULT)
ESS_DISTRICT=$(curl -sS -H "Authorization: Bearer $HQ" "$BASE/countries/$ESS/dashboard/" | pick "['by_district'][0]['id']")
ESS_PROGRAM=$(curl -sS -H "Authorization: Bearer $HQ" "$BASE/countries/$ESS/dashboard/" | pick "['by_program'][0]['id']")
ULT_DISTRICT=$(curl -sS -H "Authorization: Bearer $HQ" "$BASE/countries/$ULT/dashboard/" | pick "['by_district'][0]['id']")
ULT_PROGRAM=$(curl -sS -H "Authorization: Bearer $HQ" "$BASE/countries/$ULT/dashboard/" | pick "['by_program'][0]['id']")

# 2. A Westeros officer sees only Westeros. Reading Essos is 404; writing there is 403.
OFFICER=$(token westeros_officer)
get "$OFFICER" countries/
get "$OFFICER" "countries/$ESS/"
post "$OFFICER" records/ "{\"country\":$ESS,\"district\":$ESS_DISTRICT,\"program\":$ESS_PROGRAM,\"beneficiary_reference\":\"DEMO-DENIED-1\",\"registration_date\":\"2026-01-15\"}"

# 3. An Essos officer registers over the API. The record is pending and HQ reads 301/290/11.
ESSOS=$(token essos_officer)
post "$ESSOS" records/ "{\"country\":$ESS,\"district\":$ESS_DISTRICT,\"program\":$ESS_PROGRAM,\"beneficiary_reference\":\"DEMO-LIVE-1\",\"registration_date\":\"2026-01-15\"}"
curl -sS -H "Authorization: Bearer $HQ" "$BASE/dashboard/" | pick "['totals']"
```

4. Sign in to http://127.0.0.1:8000/admin/ as `essos_admin`. Open **Beneficiary records**, search for `DEMO-LIVE-1`, select it and run **Approve selected pending records**. Then read HQ again: 301/291/10.

    ```bash
    curl -sS -H "Authorization: Bearer $HQ" "$BASE/dashboard/" | pick "['totals']"
    ```

5. An Ulthos registration without a verification reference is refused with `400` and a `verification_reference` field error. Nothing is saved.

    ```bash
    ULTHOS=$(token ulthos_officer)
    post "$ULTHOS" records/ "{\"country\":$ULT,\"district\":$ULT_DISTRICT,\"program\":$ULT_PROGRAM,\"beneficiary_reference\":\"DEMO-NOREF-1\",\"registration_date\":\"2026-01-15\"}"
    ```

6. As the operator, follow [Walk through role changes with one session](#walk-through-role-changes-with-one-session). Change `demo_user` from Westeros officer to Essos administrator, then refresh the open `demo_user` session: it shows Essos only, without signing in again.
7. Wait one minute, so the token requests above have left the sign-in budget. Then send six token requests. The first five return `200`, and the sixth returns `429` with a `Retry-After` header.

    ```bash
    sleep 60
    for attempt in 1 2 3 4 5 6; do
      curl -sS -o /dev/null -D - "$BASE/auth/token/" -H 'Content-Type: application/json' \
        --data "{\"username\":\"lep_admin\",\"password\":\"$PASSWORD\"}" | sed -n '1p;/^[Rr]etry-[Aa]fter/p'
    done
    ```

Westeros (120/120/0) and Ulthos (95/95/0) do not change at any step. The [CI badge](https://github.com/Eyansky/lep_multi-Country_platform/actions/workflows/ci.yml) links to the runs that test each revision. The automated rehearsal checks the seed and the sixth token request. It approves an existing pending record over the API, which takes HQ to 300/291/9. Steps 3 and 4 above exercise a new registration and approval in Django admin.

## 9. Development workflow

- Each feature was built on its own branch from `develop` and merged through a pull request. Each pull request describes the requirement, the changes, the commands run and their results.
- `main` holds the starter commits and receives the finished work in one release pull request from `develop`, merged with a merge commit so the feature history stays visible.
- `develop` and `main` are protected. Changes arrive through pull requests, and the CI check (`Lint, migrate and test on PostgreSQL 16`) must pass before merging.
- Commit messages use a type, a scope and an imperative subject, such as `feat(records): add country-scoped beneficiary registration`. Each feature commit includes its tests and, where relevant, its migration.

## 10. Changes to the starter application

| Area | Starter | Now | Reason |
|---|---|---|---|
| Database | SQLite | PostgreSQL 16 through `DATABASE_URL`, with SQLite kept as a quick look | Constraints, row locks and concurrency evidence need PostgreSQL. |
| Settings | Partly environment-driven | Every value is read through tested functions in `ve_platform/env.py`, and production security applies when debug is off | Behaviour differs between environments only through documented variables. |
| User model | Django's default | `accounts.User`, a custom model declared before the first migration | Django recommends a custom user model for new projects, and swapping one in later is painful. |
| Apps | `core` | `core`, `accounts`, `countries`, `records`, `reporting` | Clear boundaries for identity, tenancy, operations and reporting. |
| Dashboard | Hardcoded counts | HQ overview and country dashboards counted from records, scoped to the viewer | The brief requires live, role-aware figures. |
| API | None | Django REST Framework under `/api/v1/`, with JWT, throttles and an OpenAPI schema | The brief requires the API. |
| Admin | Default | Role-aware admin: operator-only provisioning, country-scoped business pages, audited review and suspension actions, and a header link to the dashboard | Every business role uses the admin, so it obeys the same country policy as the API. |
| Tooling | One test | pytest with a 100% statement and branch coverage gate, Ruff, CI on PostgreSQL and Redis, a measured badge and a setup rehearsal | Every revision is verified the same way. |
| Serving | `runserver` | Gunicorn and `collectstatic` for shared environments, and `runserver` for development | A production serving path. |

The project name (`ve_platform`), browser login and logout, the health check and the Bootstrap layout are kept.

## 11. Limitations and deferred work

This submission is an assessment prototype. The following limits matter when reviewing it or planning a deployment.

- **Database guarantees need PostgreSQL.** On SQLite, district and program ownership and the country immutability triggers are enforced by the application only. Concurrency evidence comes from PostgreSQL.
- **Deployment.** Compose runs PostgreSQL and Redis. A shared environment needs Gunicorn behind a TLS proxy that serves `staticfiles/`, as described in [Production settings](#production-settings).
- **Access tokens live until they expire.** Signing out revokes the refresh token. An access token stays valid for at most ten minutes, while account and membership changes still apply on its next request.
- **Request limits are approximate and need Redis across processes.** Concurrent requests can overshoot a budget slightly, and the browser sign-in forms rely on edge limits.
- **Record review UI.** The note field on the individual record page can clip at desktop widths. Use the bulk rejection action for a visible note field and a confirmation step. Approval is also available through the bulk action.
- **Deferred work.** Machine identities and mutual TLS for country systems, aggregate snapshots from in-country deployments, a dashboard cache, audit immutability in the database, row-level security, a second workflow class and record corrections. See [Designs not built](docs/TECHNICAL_DECISIONS.md#designs-not-built).

## 12. AI assistance

AI assisted with initial drafts of the countries and records API, including authentication-facing API code, error responses, throttling, pagination, schema and serializers, related tests, and the API reference. AI also assisted with the final repository review, including the local browser and Swagger checks, and with this README update. The API work was checked with lint, migrations, OpenAPI validation, the PostgreSQL test suite and live requests using seeded data.
