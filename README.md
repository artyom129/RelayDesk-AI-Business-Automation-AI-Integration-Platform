<div align="center">

# RelayDesk AI

**A lead comes in through a webhook. Six steps later it is scored, in the CRM, in the sheet, emailed and announced to the team. When a provider goes down, nothing is lost.**

English · [Русский](README.ru.md) · [Қазақша](README.kk.md)

![tests](https://github.com/artyom129/RelayDesk-AI-Business-Automation-AI-Integration-Platform/actions/workflows/tests.yml/badge.svg)

</div>

![Relay line dashboard](docs/screenshots/dashboard.png)

Every small business that sells online has the same plumbing problem. A form fires, someone copies the lead into the CRM, someone else pastes it into a spreadsheet, the welcome email goes out a day late, and when the mail provider has a bad hour nobody notices which leads fell through.

RelayDesk is the control room for that plumbing. One FastAPI service takes the lead, runs it down a line of connectors and shows you exactly where every lead is: which step passed, which one retried, which one is waiting for you in the dead-letter queue.

## The line

```text
POST /webhooks/lead
  → Normalize      clean email, name, company
  → AI qualify     score 0-100, priority, matched signals
  → CRM upsert     create or update the contact
  → Sheets log     append a row
  → Welcome email  send to the lead
  → Team alert     post to the sales chat
```

The dashboard draws this as a rack of units. Each unit shows how the last 50 leads went through it: passed, failed, retried, average time. Every run in the table gets a strip of six squares, so a broken step is visible from across the room.

Each provider unit has a switch that takes the provider down. Flip the email one, send a test lead, and you watch three attempts fail, the run stop at step five and the lead land in the dead-letter queue. Bring the provider back, press Replay, and the run continues from the welcome email. The CRM and the sheet are not touched twice.

![A run stopped at the welcome email](docs/screenshots/run-dead-letter.png)

## What I changed and why

The first version looked complete on paper: a workflow engine, retries, a dead-letter queue, connectors. Once I ran it against real failure cases, most of those words turned out to be half true.

- **Retries fired on everything.** A lead with no email was retried three times, with sleeps, before failing the same way. Connectors now say whether a failure is `retryable`. Bad input fails once; only timeouts and outages get the 0.2 s and 0.6 s backoff.
- **Replay started the whole line over.** Replaying a lead that failed at the email step created a second CRM write and a second sheet row. A dead letter now stores the payload and the position of the failed step, and the replay starts there. The new run links back to the original.
- **One crashing connector killed the request.** An exception inside a connector bubbled up as a 500 with no trace left in the database. Each step now catches it, records it as a failed step and dead-letters the lead.
- **Double delivery meant a double welcome email.** Form providers resend webhooks. The endpoint now honours an `Idempotency-Key` header, backed by a unique index, so a repeat returns the first run.
- **Anyone could post leads.** Set `RELAYDESK_WEBHOOK_SECRET` and the webhook requires the same value in `X-RelayDesk-Secret`, compared in constant time.
- **CRM IDs changed on every restart.** They were built with Python's `hash()`, which is salted per process. They now come from SHA-256, so the same email always maps to the same record.
- **The AI scorer read "capital" as "api".** Keywords matched inside other words. Matching is now whole words only, and a budget of `"abc"`, `NaN` or a negative number no longer crashes scoring.
- **A second form submission erased what we knew.** Sending a lead again with an empty company blanked the company in the CRM. Known fields are now kept when the new value is empty.
- **A paused workflow still accepted work.** Pausing now returns 409 to webhooks and manual runs.
- **The dashboard counts were wrong.** SQLAlchemy types `sum(status == 'success')` as a boolean, so two successes showed as one. Counts now go through `case()`.

Tests went from 3 small files to 27 tests that cover each of these: outages, flaky providers, replays, idempotency, the secret, the HTML and JSON 404s. They run on an in-memory database and never touch `data/`.

The UI was a generic card grid. I rebuilt it around one idea: the line is the product, so the line is the screen. Graphite surfaces, green, amber and red only where they mean passed, retried and failed, and the trace strip as the one detail that repeats everywhere. It works in light and dark and down to a phone.

<p align="center"><img src="docs/screenshots/mobile-light.png" width="300" alt="Mobile, light theme"></p>

## Run it

```bash
python -m venv .venv
.venv\Scripts\activate          # macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
python seed_demo.py             # 11 runs, two outages, one replay
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`. Swagger lives at `/docs`. Docker: `docker compose up --build`.

Send a lead:

```bash
curl -X POST http://127.0.0.1:8000/webhooks/lead \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: evt_001" \
  -d @examples/lead-webhook.json
```

Tests: `pytest -q`

## API

| Method | Path | What it does |
| --- | --- | --- |
| POST | `/webhooks/lead` | Run a lead down the line (secret and idempotency key optional) |
| POST | `/workflows/{id}/run` | Manual run with any payload |
| POST | `/api/dead-letters/{id}/replay` | Continue a failed run from the step that failed |
| GET | `/api/runs`, `/api/runs/{id}` | Run history and per-step detail |
| GET | `/api/dead-letters` | What is waiting and what was replayed |
| GET | `/api/contacts`, `/api/workflows` | CRM contacts and the line definition |
| GET | `/health` | Database check and which providers are down |

## Going live

The connectors here are local stand-ins and never call a real provider. Each one is a class with `execute(action, payload)` returning a `ConnectorResult`. Write that class for HubSpot, SendGrid, Google Sheets or Slack, register it, and the engine, the retries, the replay and the dashboard work unchanged. More in [docs/architecture.md](docs/architecture.md).

This is a portfolio project, not client work.

## Author

[Koncha Artyom](https://github.com/artyom129) · MIT License
