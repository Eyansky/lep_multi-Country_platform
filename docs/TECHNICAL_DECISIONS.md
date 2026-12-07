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
