# Preventing another silent catalog wipe

## What we are defending against

The nightly refresh deleted all 5,000 guidelines, then failed to upload any replacements because
the upstream publisher renamed `procedure_codes` to `codes`. The job exited 0, cron recorded a
success, and the matcher logged the empty catalog with the same INFO line it uses for a normal
no-match. The catalog was empty for roughly eight hours and nobody was paged.

Three things made a field rename into an outage:

1. We forwarded upstream JSON to the API verbatim, so a rename became a data problem instead of a
   parse error.
2. We deleted before we knew the new data was good, with no transaction.
3. We reported success unconditionally, and our health signals looked identical to a healthy system.

The guardrails below are ordered so that each one alone would have downgraded the severity.

---

## 1. Validate schema and types at the boundary

Nothing from an external publisher should reach the API without passing through a model we own.
The pipeline currently has no such layer — it loads JSON and posts the dicts.

Add an explicit upstream model whose only job is to describe what the publisher sends, and an
explicit mapping into our API's shape. Unknown fields must be an error, not something Pydantic
quietly drops.

```python
# pipeline/schema.py
from pydantic import BaseModel, ConfigDict, Field, field_validator

CODE_RE = r"^\d{5}-\d{4}-\d{2}$"


class UpstreamGuideline(BaseModel):
    """Exactly what the publisher sends us. Anything else is a contract break."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    codes: str = Field(min_length=1)
    content: str = Field(min_length=1)

    @field_validator("codes")
    @classmethod
    def every_code_is_well_formed(cls, v: str) -> str:
        import re

        for code in v.split(","):
            if not re.fullmatch(CODE_RE, code.strip()):
                raise ValueError(f"malformed drug code: {code!r}")
        return v

    def to_api_payload(self) -> dict:
        return {
            "name": self.name,
            "procedure_codes": self.codes,
            "content": self.content,
        }
```

Two properties matter here. `extra="forbid"` means a rename or an added field fails loudly on row
one instead of silently dropping data. `to_api_payload` is the single place the two field names are
connected, so the mapping is reviewable and testable.

Tighten the API side to match:

- Put `model_config = ConfigDict(extra="forbid")` on `GuidelineIn`.
- Change `content: str = ""` to `content: str = Field(min_length=1)`. A guideline with no criteria
  is not a valid guideline, and today the default silently creates them.

### Validate the whole file before touching anything

Per-row validation is not enough. A file that parses cleanly can still be wrong.

```python
MIN_ROWS = 4_000          # absolute floor
MAX_DRIFT = 0.20          # relative to what is currently live
```

Abort the run if the row count is below the floor, if it drifts more than `MAX_DRIFT` from the live
count, if there are duplicate names, or if a sample of codes known to be in production no longer
resolves. Log the reason and exit non-zero without mutating the catalog.

### Run the check before the destructive job

Schedule validation as its own cron entry ahead of the refresh, so a bad file pages someone while
the catalog is still intact:

```cron
45 1 * * * cd /srv/guidelines-catalog && uv run python pipeline/validate.py   # 30 min head start
15 2 * * * cd /srv/guidelines-catalog && uv run python pipeline/upload.py
```

---

## 2. Logging and observability

Today the only output is `print` to a file at `/var/log/guidelines-catalog/refresh.log` that nobody
reads. Logs alone would not have caught this — the failure was visible in that file all night.
Logging needs to feed something that can page a human.

**Structured logs.** Replace `print` with the stdlib `logging` module emitting JSON, carrying a
`run_id` on every line plus the stage and counts:

```python
log.info("refresh_stage_complete", extra={
    "run_id": run_id, "stage": "upload",
    "attempted": len(new_guidelines), "succeeded": uploaded, "failed": len(errors),
})
```

Log every distinct error at least once. The current code prints only the first three of 5,200, so
the `procedure_codes` message appeared once and scrolled away.

**Metrics.** Emit at minimum: rows read from upstream, rows written, rows archived, run duration,
run outcome, and live catalog count after the run. There is no metrics pipeline in the repo at all
today, so this is new infrastructure rather than a tweak.

**Fix the matcher's signal.** It currently catches every exception and logs "using fallback" at
INFO, which is why a total outage looked normal. Separate the three cases:

| Case | Level | Meaning |
|---|---|---|
| API call raised | ERROR | catalog unreachable, alert |
| Empty candidate list | INFO with counter | possibly normal, alert on rate |
| Candidate matched | INFO | healthy |

Then alert on the fallback *rate*, not individual lines. A jump to 100% is the signal we missed.

**Retention.** `match_log` grows without bound and has no index on `guideline_uuid` or `matched_at`.
Add a retention policy before it becomes the next incident.

---

## 3. Error handling and failure semantics

The governing rule: **the exit code is the contract with cron.** Everything else is commentary.

- Remove the unconditional `sys.exit(0)`. Exit non-zero if any batch failed, and also if
  `uploaded < len(new_guidelines)` — a partial success is a failure for a full-replace job.
- Fail closed. On any doubt, leave the existing catalog in place. An hour-old catalog is vastly
  better than an empty one, because an empty catalog sends every request to manual review.
- Cap retries. `delete_batch` retries `requests.Timeout` in an uncapped `while True`, so a slow API
  turns the job into a process that never exits. Use bounded retries with exponential backoff, and
  note that only `Timeout` is handled — a `ConnectionError` escapes and crashes with a traceback.
- Never swallow exception classes wholesale. The matcher's bare `except Exception` is the reason the
  outage was invisible from its logs.
- Add a lockfile so a hung run cannot overlap with the next night's, and a wall-clock timeout that
  kills the job rather than letting it run into business hours.

---

## 4. Make the write atomic (the one that makes this a non-event)

Validation reduces the chance of bad input. Atomicity removes the possibility that a failed run
leaves an empty catalog, whatever the cause. As long as a full replace is expressible as a client
driven `DELETE` followed by a `POST`, some future run will stop between the two.

Move the operation server-side into a single `POST /guidelines/refresh` that, in one transaction:

1. bulk-loads the incoming rows into a staging table,
2. upserts them into `guideline` keyed on a stable identifier,
3. archives rows absent from the incoming set instead of hard-deleting them,
4. commits, or rolls back leaving the live catalog untouched.

Two supporting changes this needs:

- **A stable key.** UUIDs are regenerated every run today, so even a *successful* refresh orphans
  `match_log` and breaks any consumer caching a UUID. Ask the publisher for a stable id, or derive
  one deterministically from name plus codes.
- **Soft delete.** Hard deletes destroyed the 300 archived guidelines, which are our data and cannot
  be reconstructed from upstream. Archival state must survive a refresh.

Also remove `DELETE /guidelines/batch` from the API surface once nothing calls it. An unauthenticated
endpoint that can empty the catalog should not exist.

---

## 5. Alerting

Logs and metrics only prevent recurrence if something wakes a person. Minimum set:

- **Job failure** — page on non-zero exit from the nightly run.
- **Dead man's switch** — page if the run does not report *at all* by 03:00. A job that never fires
  is the failure mode that most resembles success, and cron will not tell us.
- **Catalog floor** — page if the live guideline count drops below a threshold, checked
  independently of the pipeline. This is the backstop that catches causes we have not thought of.
- **Matcher fallback rate** — page if it exceeds its normal band.

---

## 6. Catch it in CI, not at 02:15

There are currently no tests in the repo. The single highest-value one asserts the contract that
broke:

```python
def test_upstream_file_satisfies_the_api_contract():
    rows = json.loads(Path("pipeline/data/new_guidelines.json").read_text())
    for row in rows:
        GuidelineIn(**UpstreamGuideline(**row).to_api_payload())
```

Add alongside it: a test that the pipeline exits non-zero when the API rejects a batch, and a test
that a failed refresh leaves the catalog unchanged. Wire these into CI so they gate merges.

Because the upstream file is refetched nightly, CI cannot see tomorrow's copy — which is exactly why
the pre-flight validation job in section 1 exists. CI protects against our changes, the pre-flight
job protects against theirs.

---

## 7. Recovery path

This morning's restore was done by hand, which is fine once and not a plan.

- Snapshot the `guideline` table immediately before every refresh, and retain enough snapshots to
  cover a weekend.
- Script the restore and test it on a schedule, so recovery time is known rather than discovered.
- `deploy.sh prod` currently only echoes what it would do, so there is no verified path to
  production at all. That needs wiring up, with a pre-migration backup and a rollback step, before
  any of the above can actually ship.

---

## Priority

| # | Change | Effort | Prevents |
|---|---|---|---|
| 1 | Explicit upstream model with `extra="forbid"` and mapping | Small | This exact bug |
| 2 | Non-zero exit on any failure, fail closed | Small | Silent failure |
| 3 | Upload before delete, or skip the delete entirely | Small | Empty catalog |
| 4 | Contract test in CI | Small | Regression |
| 5 | Alert on job failure plus dead man's switch | Medium | Nobody noticing |
| 6 | Whole-file plausibility gate and pre-flight job | Medium | Bad-but-parseable input |
| 7 | Matcher distinguishes error from no-match | Small | Blind health signal |
| 8 | Transactional staging-and-swap refresh endpoint | Large | The entire class of failure |
| 9 | Stable keys and soft delete | Large | UUID churn, archived data loss |
| 10 | Automated snapshots and scripted restore | Medium | Slow manual recovery |

Items 1 through 3 are what has to be true before tonight's run. The rest is the work that stops the
next variant.
