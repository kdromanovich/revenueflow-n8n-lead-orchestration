# RevenueFlow — AI Lead Qualification and Outreach

[![Workflow checks](https://github.com/kdromanovich/revenueflow-n8n-lead-orchestration/actions/workflows/validate.yml/badge.svg)](https://github.com/kdromanovich/revenueflow-n8n-lead-orchestration/actions/workflows/validate.yml)

[Русская версия](README_RU.md) · [Architecture](docs/ARCHITECTURE.md) · [Setup](docs/SETUP.md) · [Data contract](docs/DATA_CONTRACT.md)

An n8n workflow for validating inbound B2B leads, enriching company context, calculating lead priority, updating HubSpot, and routing personalized outreach.

## What the workflow does

1. Accepts a lead from a manual demo or a `POST` webhook.
2. Normalizes fields and validates contact data, intent, and consent.
3. Creates a fingerprint to prevent repeated processing.
4. Retrieves company context from the submitted website.
5. Requests a structured company assessment from OpenRouter.
6. Calculates a 100-point lead score from explicit rules and AI fit.
7. Creates or updates the HubSpot contact.
8. Generates personalized outreach.
9. Requests manager approval before sending to HOT leads.
10. Sends WARM outreach automatically and prepares COLD follow-ups with a seven-day deadline.

## Architecture

```mermaid
flowchart TD
    A["Manual demo or POST webhook"] --> B["Normalize and deduplicate"]
    B --> C{"Demo mode?"}
    C -->|Yes| D["Generated company context"]
    C -->|No| E["Website context and OpenRouter"]
    D --> F["Lead score"]
    E --> F
    F --> G["HubSpot upsert"]
    G --> H{"Lead tier"}
    H -->|HOT| I["Manager approval"]
    H -->|WARM| J["Gmail outreach"]
    H -->|COLD| K["Day-seven handoff"]
    I --> L["Gmail and Telegram"]
    J --> M["Result and metrics"]
    K --> M
    L --> M
```

## Scoring model

| Component | Maximum |
| --- | ---: |
| Budget | 30 |
| Timeline | 20 |
| Company size | 15 |
| Business email | 10 |
| AI fit | 20 |
| Data completeness | 5 |

`HOT` starts at 75 points, `WARM` at 50 points, and lower scores are routed to `COLD`.

## Demo

1. Import [`workflows/revenueflow-ai-lead-qualification.json`](workflows/revenueflow-ai-lead-qualification.json) into n8n.
2. Leave `REVENUEFLOW_DEMO_MODE` unset or set it to `true`.
3. Click **Run Demo**.
4. Inspect **Record Metrics and Return Result**.

The demo uses fictional lead data and simulates CRM, email, approval, and Telegram actions.

## Replay a seven-day follow-up in seconds

Use a fresh temporary database, Node 22+ and Python 3.12. The example runs the exported Code nodes with a fictional lead. It only writes to a SQLite test inbox.

```bash
workdir=$(mktemp -d)
db="$workdir/nurture.sqlite"
node scripts/run-demo-path.mjs --cold-json | python3 scripts/nurture.py --db "$db" enqueue
python3 scripts/nurture.py --db "$db" --now 2026-01-08T11:59:59Z tick
python3 scripts/nurture.py --db "$db" --now 2026-01-08T12:00:00Z tick
python3 scripts/nurture.py --db "$db" --now 2026-01-08T12:00:00Z tick
python3 scripts/nurture.py --db "$db" show
```

The three ticks write **0, 1, 0** inbox entries. Repeat on a new database and run the following command after enqueue to see cancellation.

```bash
python3 scripts/nurture.py --db "$db" --now 2026-01-03T09:00:00Z reply --email maya.chen@asterline.example
```

The same command accepts `unsubscribe` in place of `reply`. Run `python3 -m unittest discover -s tests -v` to exercise concurrent workers, out-of-order stops and rollback after a simulated failure. See [delivery semantics](docs/ARCHITECTURE.md#day-seven-sandbox).

## Live configuration

Follow [SETUP.md](docs/SETUP.md) to configure OpenRouter, HubSpot, Gmail, Telegram, webhook protection, and the `REVENUEFLOW_*` variables. Set `REVENUEFLOW_DEMO_MODE=false` after the live credentials and destination IDs are assigned.

## Repository structure

```text
workflows/       n8n workflow file
sample-data/     example leads and approval payloads
docs/            architecture, setup, and data contract
scripts/         local workflow checks
tests/           automated tests
```

## License

See [LICENSE](LICENSE).
