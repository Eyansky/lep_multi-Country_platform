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

**Trade-offs.** Directory filtering uses subqueries on the membership table rather than a single join. This keeps scope and counts exact. It relies on the membership indexes planned for the isolation and performance work.
