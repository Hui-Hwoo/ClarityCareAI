# guidelines-catalog

Last night the nightly refresh pipeline ran. The upload failed, nothing it was meant to write got
written, and by the time anyone looked the catalog was empty. Nobody was paged. This morning we
restored the previous data by hand from a backup, which is where the catalog stands now.

The next scheduled run is tonight. Figure out what happened, fix it properly, and walk us through how
your fix reaches production safely, before tonight's run.

## What this service does

Prior authorization is the check an insurer runs before agreeing to pay for a drug. The question it
answers is whether a particular request meets the clinical criteria for that drug. Those criteria
live in guidelines, and this service owns the catalog of them.

A review starts from the drug's code. If the catalog has a guideline for that code, the reviewer
follows its criteria and reaches a decision. If nothing matches, the request goes to a person for
manual review instead.

## What a guideline is

One guideline is one review rule. Here is a real row from the catalog:

| | |
|---|---|
| Name | Ticagrelor quantity limit review (self-administered) |
| Drug codes it covers | `17028-5225-47`, `61825-9447-87`, `26609-4421-17` |
| Criteria | *Documentation submitted with the request is checked for legibility and for the presence of the prescriber signature. Unsigned attachments are treated as incomplete.* |
| Still current | yes |

So when a request comes in for one of those three codes, this is the rule the reviewer applies: check
the paperwork is legible and signed, and treat it as incomplete if it is not. Criteria in the real
world get a lot longer than this, but they are the same kind of thing — conditions a request has to
satisfy, written for a human to follow.

The catalog holds about 5,000 of these. Some are no longer current, either superseded by a newer
revision of the same rule or withdrawn outright.

## The pieces

```mermaid
flowchart TD
    db[("Postgres")] <--> api["API"]
    matcher["Matcher"] -->|"is there a guideline for this code?"| api
    pipe["Nightly guidelines sync"] --> api
    cron["cron, 2:15am"] -.-> pipe
```

- `api/` — owns the catalog. Everything that reads or writes a guideline goes through it. Nothing
  else talks to the database.
- `pipeline/` — the scheduled refresh job. It reads the latest guidelines from upstream and sends
  them to the API over HTTP. The file it reads, `pipeline/data/new_guidelines.json`, is what the
  upstream publisher gives us. They decide its shape and its schedule, we do not, and tonight's run
  fetches a fresh copy of it either way. Treat it as read-only.
- `matcher/` — asks the API whether a guideline exists for a given drug code.
- `ops/crontab` — when the refresh runs, and the read-only pre-flight check that runs 30
  minutes ahead of it.
- `migrations/` — Alembic schema migrations.
- `deploy.sh` — how a change ships. Takes `dev` or `prod`.

## This is a demo

Everything here runs on your machine: one Postgres in a container, 5,000 guidelines, a few small
services. Production is a different shape, and this repo does not describe it. If you need to know
something about how any of this runs for real, ask.

## Setup

Do this before the session starts, not on the call.

**Docker Desktop.** Install from [docker.com](https://www.docker.com/products/docker-desktop/) and
leave it running. Check it works:

```
docker run hello-world
```

**uv.** Installs Python 3.12 for you on first run.

```
curl -LsSf https://astral.sh/uv/install.sh | sh
uv --version
```

**AI tools, if you use them.** Allowed, not expected. Work however you normally would. If you do want
them, have them signed in to your own account beforehand, since we do not supply keys.

Nothing else to install. The services run in containers, the pipeline runs on your machine through
uv.

## Start the stack

```
docker compose up -d
./seed.sh
curl localhost:8000/guidelines/count
```

The first `docker compose up` builds the images and takes a few minutes, so run it as soon as you
get the repo. Postgres ends up on `localhost:55432` and the API on `localhost:8000`.

## Commands

| What | Command |
|---|---|
| Check tonight's upstream file without writing anything | `uv run python -m pipeline.validate` |
| Run the refresh pipeline | `uv run python -m pipeline.upload` |
| Run the tests | `uv run pytest` |
| Re-seed the catalog | `./seed.sh` |
| Open a database shell | `docker compose exec db psql -U guidelines -d guidelines` |
| Count both tables | `docker compose exec db psql -U guidelines -d guidelines -c "SELECT (SELECT count(*) FROM guideline) AS guidelines, (SELECT count(*) FROM match_log) AS match_log;"` |
| Matcher logs | `docker compose logs -f matcher` |
| API logs | `docker compose logs -f api` |
| All logs at once | `docker compose logs -f` |
| Deploy | `./deploy.sh dev` or `./deploy.sh prod` |
| Full reset | `docker compose down -v` |

The database shell runs inside the container, so you do not need Postgres installed locally. The two
tables are `guideline` and `match_log`. `\dt` lists them, `\d guideline` describes one, `\q` quits.

A full reset drops the database volume, so start the stack again afterwards.
